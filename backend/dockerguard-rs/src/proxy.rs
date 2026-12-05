//! The sockets: read one request, check it, rebuild it for Docker, stream the answer back.

use std::collections::HashSet;
use std::io::{self, Read, Write};
use std::net::Shutdown;
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde_json::Value;

use crate::policy::{self, denied, Denied, Kind, Plan, LABEL, MAX_JSON};

const MAX_HEAD: usize = 64 * 1024;
const MAX_INSPECT: u64 = 4 * 1024 * 1024;
const CLIENT_IDLE: Duration = Duration::from_secs(300); // the runner's longest timeout for one call
const DOCKER_ANSWER: Duration = Duration::from_secs(30);
// Room to spare for deeply nested JSON: an overflow would take down the whole guard. Untouched pages cost nothing.
const STACK: usize = 1024 * 1024;
const BUF: usize = 64 * 1024;
/// The only request headers passed on; everything else the client sends is dropped.
const FORWARD: [&str; 3] = ["content-type", "user-agent", "accept"];

enum Failure {
    Refused(Denied),
    /// The connection broke. `before_docker` means the client can still be told.
    Broken {
        before_docker: bool,
        error: io::Error,
    },
}

impl From<Denied> for Failure {
    fn from(d: Denied) -> Self {
        Failure::Refused(d)
    }
}

fn client_io(error: io::Error) -> Failure {
    Failure::Broken { before_docker: true, error }
}

fn docker_io(error: io::Error) -> Failure {
    Failure::Broken { before_docker: false, error }
}

pub struct Upstream {
    path: String,
    ok: Mutex<HashSet<String>>,
}

impl Upstream {
    pub fn new(path: &str) -> Upstream {
        Upstream { path: path.to_string(), ok: Mutex::new(HashSet::new()) }
    }

    fn connect(&self) -> io::Result<UnixStream> {
        UnixStream::connect(&self.path)
    }

    fn get_json(&self, path: &str) -> Result<Value, Denied> {
        let silent = |_| denied(502, "Docker did not answer.");
        let mut s = self.connect().map_err(silent)?;
        s.set_read_timeout(Some(DOCKER_ANSWER)).map_err(silent)?;
        s.set_write_timeout(Some(DOCKER_ANSWER)).map_err(silent)?;
        // HTTP/1.0: the answer is never chunked and ends when Docker closes the connection.
        s.write_all(format!("GET {path} HTTP/1.0\r\nHost: docker\r\n\r\n").as_bytes()).map_err(silent)?;
        let mut data = Vec::new();
        s.take(MAX_INSPECT).read_to_end(&mut data).map_err(silent)?;
        parse_json_response(&data)
    }

    /// Only containers the CI runner made (they carry the kern.ci label) may be operated on.
    fn is_ci_container(&self, cid: &str) -> Result<bool, Denied> {
        if self.ok.lock().unwrap_or_else(|e| e.into_inner()).contains(cid) {
            return Ok(true);
        }
        let info = self.get_json(&format!("/containers/{cid}/json"))?;
        if info["Config"]["Labels"][LABEL].as_str() != Some("1") {
            return Ok(false);
        }
        let mut ok = self.ok.lock().unwrap_or_else(|e| e.into_inner());
        if ok.len() > 5000 {
            ok.clear();
        }
        ok.insert(cid.to_string());
        Ok(true)
    }

    fn authorise(&self, p: &Plan) -> Result<(), Denied> {
        let mut cid = p.cid.clone();
        if let Some(eid) = &p.eid {
            let info = self.get_json(&format!("/exec/{eid}/json"))?;
            let owner = info["ContainerID"].as_str().filter(|c| policy::is_hex_id(c));
            cid = Some(owner.ok_or_else(|| denied(404, "No such exec."))?.to_string());
        }
        if let Some(cid) = cid {
            if !self.is_ci_container(&cid)? {
                return Err(denied(403, "That container is not a CI container."));
            }
        }
        if let Some(net) = &p.net {
            if self.get_json(&format!("/networks/{net}"))?["Labels"][LABEL].as_str() != Some("1") {
                return Err(denied(403, "That network is not a CI network."));
            }
        }
        Ok(())
    }
}

fn find(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack.windows(needle.len()).position(|w| w == needle)
}

fn parse_json_response(data: &[u8]) -> Result<Value, Denied> {
    let silent = || denied(502, "Docker did not answer.");
    let end = find(data, b"\r\n\r\n").ok_or_else(silent)?;
    let head = std::str::from_utf8(&data[..end]).map_err(|_| silent())?;
    let mut lines = head.split("\r\n");
    if lines.next().and_then(|l| l.split(' ').nth(1)) != Some("200") {
        return Err(denied(404, "No such container."));
    }
    let mut body = &data[end + 4..];
    for line in lines {
        let (k, v) = line.split_once(':').ok_or_else(silent)?;
        if k.eq_ignore_ascii_case("transfer-encoding") {
            return Err(silent());
        }
        if k.eq_ignore_ascii_case("content-length") {
            let n: usize = v.trim().parse().map_err(|_| silent())?;
            body = body.get(..n).ok_or_else(silent)?;
        }
    }
    serde_json::from_slice(body).map_err(|_| silent())
}

struct Request {
    method: String,
    target: String,
    headers: Vec<(String, String)>,
    length: u64,
    /// Body bytes that arrived with the head.
    rest: Vec<u8>,
}

fn is_token(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&b))
}

/// Parse the head (without the final blank line). Any control character but tab is refused: Docker
/// also ends a line at a bare LF, so one inside a "header" would smuggle in more headers or requests.
fn parse_head(head: &[u8], rest: Vec<u8>) -> Result<Request, Denied> {
    let bad = |m: &str| denied(400, m);
    let text: String = head.iter().map(|&b| b as char).collect(); // latin-1
    let mut lines = text.split("\r\n");
    let first: Vec<&str> = lines.next().unwrap_or("").split(' ').collect();
    let [method, target, version] = first[..] else { return Err(bad("Bad request.")) };
    if !matches!(method, "GET" | "HEAD" | "POST" | "PUT" | "DELETE") || !matches!(version, "HTTP/1.0" | "HTTP/1.1") {
        return Err(bad("Bad request."));
    }
    let mut headers = Vec::new();
    let mut length: Option<u64> = None;
    for line in lines {
        if line.chars().any(|c| c.is_control() && c != '\t') {
            return Err(bad("Bad header."));
        }
        let (name, value) = line.split_once(':').ok_or_else(|| bad("Bad header."))?;
        if !is_token(name) {
            return Err(bad("Bad header."));
        }
        let (name, value) = (name.to_ascii_lowercase(), value.trim_matches([' ', '\t']));
        if name == "transfer-encoding" {
            return Err(denied(411, "Chunked requests are not supported."));
        }
        if name == "content-length" {
            if length.is_some() || value.is_empty() || !value.bytes().all(|b| b.is_ascii_digit()) {
                return Err(bad("Bad Content-Length."));
            }
            length = Some(value.parse().map_err(|_| bad("Bad Content-Length."))?);
        }
        headers.push((name, value.to_string()));
    }
    Ok(Request { method: method.into(), target: target.into(), headers, length: length.unwrap_or(0), rest })
}

fn read_request(client: &mut UnixStream) -> Result<Request, Failure> {
    let mut buf = Vec::new();
    let mut chunk = [0u8; 8192];
    loop {
        let n = client.read(&mut chunk).map_err(client_io)?;
        if n == 0 {
            return Err(client_io(io::ErrorKind::UnexpectedEof.into()));
        }
        let from = buf.len().saturating_sub(3);
        buf.extend_from_slice(&chunk[..n]);
        let end = find(&buf[from..], b"\r\n\r\n").map(|i| i + from);
        if end.unwrap_or(buf.len()) > MAX_HEAD {
            return Err(denied(431, "Request head too large.").into());
        }
        if let Some(end) = end {
            let rest = buf.split_off(end + 4);
            return Ok(parse_head(&buf[..end], rest)?);
        }
    }
}

fn read_body(client: &mut UnixStream, req: &Request) -> Result<Vec<u8>, Failure> {
    if req.length > MAX_JSON {
        return Err(denied(413, "Body too large.").into());
    }
    let mut body = req.rest.clone();
    body.truncate(req.length as usize);
    let missing = req.length - body.len() as u64;
    client.take(missing).read_to_end(&mut body).map_err(client_io)?;
    if body.len() as u64 != req.length {
        return Err(client_io(io::ErrorKind::UnexpectedEof.into()));
    }
    Ok(body)
}

/// Copy until `src` ends. Plain read/write with one buffer per connection.
fn pump(src: &mut impl Read, dst: &mut impl Write, buf: &mut [u8]) -> io::Result<u64> {
    let mut total = 0;
    loop {
        let n = match src.read(buf) {
            Ok(0) => return Ok(total),
            Ok(n) => n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        };
        dst.write_all(&buf[..n])?;
        total += n as u64;
    }
}

fn forward(client: &mut UnixStream, upstream: &Upstream) -> Result<(), Failure> {
    client.set_read_timeout(Some(CLIENT_IDLE)).map_err(client_io)?;
    let req = read_request(client)?;
    let plan = policy::plan(&req.method, &req.target)?;
    upstream.authorise(&plan)?;

    let body = if plan.kind.has_json_body() {
        Some(policy::clean_body(plan.kind, &read_body(client, &req)?)?)
    } else {
        // Only an archive upload has any other body: older Docker versions take settings from the
        // body of other calls (container start), which would go round the checks above.
        if plan.kind != Kind::ArchivePut && req.length != 0 {
            return Err(denied(400, "This call takes no body.").into());
        }
        None
    };

    let hijack = plan.kind == Kind::ExecStart;
    let mut head = format!("{} {} HTTP/1.1\r\nHost: docker\r\n", req.method, plan.target).into_bytes();
    for (name, value) in req.headers.iter().filter(|(n, _)| FORWARD.contains(&n.as_str())) {
        head.extend_from_slice(name.as_bytes());
        head.extend_from_slice(b": ");
        head.extend(value.chars().map(|c| c as u8)); // back to the latin-1 bytes received
        head.extend_from_slice(b"\r\n");
    }
    head.extend_from_slice(if hijack { b"Connection: Upgrade\r\nUpgrade: tcp\r\n" } else { b"Connection: close\r\n" });
    let length = body.as_ref().map_or(req.length, |b| b.len() as u64);
    if body.is_some() || length != 0 || matches!(req.method.as_str(), "POST" | "PUT") {
        head.extend_from_slice(format!("Content-Length: {length}\r\n").as_bytes());
    }
    head.extend_from_slice(b"\r\n");
    if let Some(b) = &body {
        head.extend_from_slice(b);
    }

    let mut up = upstream.connect().map_err(client_io)?;
    up.write_all(&head).map_err(docker_io)?;
    let mut buf = vec![0u8; BUF];
    if body.is_none() && req.length != 0 {
        let early = &req.rest[..(req.rest.len() as u64).min(req.length) as usize];
        let missing = req.length - early.len() as u64;
        let sent = up.write_all(early).and_then(|()| pump(&mut (&mut *client).take(missing), &mut up, &mut buf));
        match sent {
            Ok(n) if n == missing => {}
            Ok(_) => return Err(docker_io(io::ErrorKind::UnexpectedEof.into())),
            // Docker may answer and stop reading early (a bad archive): still pass its answer on.
            Err(e) if matches!(e.kind(), io::ErrorKind::BrokenPipe | io::ErrorKind::ConnectionReset) => {}
            Err(e) => return Err(docker_io(e)),
        }
    }

    // A step's output flows back for as long as it runs. Nothing more from the client is ever passed
    // on (the runner sends no input); we only notice it hanging up, and tell Docker.
    let watcher = if hijack {
        client.set_read_timeout(None).map_err(docker_io)?;
        let mut from_client = client.try_clone().map_err(docker_io)?;
        let to_docker = up.try_clone().map_err(docker_io)?;
        let spawned = thread::Builder::new().stack_size(STACK).spawn(move || {
            let mut sink = [0u8; 512];
            while matches!(from_client.read(&mut sink), Ok(n) if n > 0) {}
            let _ = to_docker.shutdown(Shutdown::Write);
        });
        Some(spawned.map_err(docker_io)?)
    } else {
        None
    };
    let relayed = pump(&mut up, client, &mut buf);
    if let Some(w) = watcher {
        let _ = client.shutdown(Shutdown::Both);
        let _ = w.join();
    }
    relayed.map(|_| ()).map_err(docker_io)
}

fn reply(client: &mut UnixStream, status: u16, message: &str) {
    let body = serde_json::json!({ "message": message }).to_string();
    let _ = client.write_all(
        format!(
            "HTTP/1.1 {status} Error\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        )
        .as_bytes(),
    );
}

fn handle(mut client: UnixStream, upstream: &Upstream) {
    match forward(&mut client, upstream) {
        Ok(()) => {}
        Err(Failure::Refused(d)) => {
            eprintln!("WARNING kern.ci.guard: refused: {:?}", d.message);
            reply(&mut client, d.status, &d.message);
        }
        Err(Failure::Broken { before_docker, error }) => {
            eprintln!("INFO kern.ci.guard: connection ended: {error}");
            if before_docker {
                reply(&mut client, 502, "Docker is not reachable.");
            }
        }
    }
}

/// Bind `listen` (readable and writable by owner and group only).
pub fn bind(listen: &str) -> io::Result<UnixListener> {
    if let Some(dir) = Path::new(listen).parent() {
        std::fs::create_dir_all(dir)?;
    }
    match std::fs::remove_file(listen) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
        _ => {}
    }
    let listener = UnixListener::bind(listen)?;
    std::fs::set_permissions(listen, std::fs::Permissions::from_mode(0o660))?;
    Ok(listener)
}

pub fn serve(listener: UnixListener, upstream: Upstream) {
    let upstream = Arc::new(upstream);
    for conn in listener.incoming() {
        match conn {
            Ok(client) => {
                let upstream = Arc::clone(&upstream);
                if let Err(e) = thread::Builder::new().stack_size(STACK).spawn(move || handle(client, &upstream)) {
                    eprintln!("ERROR kern.ci.guard: cannot start a thread: {e}");
                }
            }
            Err(e) => {
                eprintln!("ERROR kern.ci.guard: accept failed: {e}");
                thread::sleep(Duration::from_millis(100));
            }
        }
    }
}

/// For the container health check: is the guard up, and does Docker answer through it?
pub fn health(listen: &str) -> io::Result<bool> {
    let mut s = UnixStream::connect(listen)?;
    s.set_read_timeout(Some(Duration::from_secs(4)))?;
    s.write_all(b"GET /_ping HTTP/1.0\r\n\r\n")?;
    let mut data = Vec::new();
    s.take(4096).read_to_end(&mut data)?;
    Ok(data.split(|&b| b == b'\r').next().is_some_and(|line| find(line, b" 200 ").is_some()))
}
