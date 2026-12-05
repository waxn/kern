//! What the guard lets through. Pure functions: no sockets here.
//!
//! The Python guard (`notes/dockerguard.py`) is the reference. This one may refuse more than it,
//! never less; `notes/test_dockerguard.py` runs its cases against both and compares them.

use serde_json::{Map, Value};

pub const LABEL: &str = "kern.ci";
pub const WORKDIR: &str = "/workspace";
pub const MAX_JSON: u64 = 1024 * 1024;
pub const PIDS_LIMIT: u64 = 4096; // keeps a fork bomb in a job from taking the host down

#[derive(Debug)]
pub struct Denied {
    pub status: u16,
    pub message: String,
}

pub fn denied(status: u16, message: impl Into<String>) -> Denied {
    Denied { status, message: message.into() }
}

fn forbid(message: impl Into<String>) -> Denied {
    denied(403, message)
}

fn bad(message: impl Into<String>) -> Denied {
    denied(400, message)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Ping,
    Image,
    Pull,
    Create,
    List,
    NetCreate,
    NetList,
    NetDelete,
    Delete,
    Start,
    Kill,
    Stop,
    ExecCreate,
    ArchivePut,
    ArchiveGet,
    ExecStart,
    ExecInspect,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Ping => "ping",
            Kind::Image => "image",
            Kind::Pull => "pull",
            Kind::Create => "create",
            Kind::List => "list",
            Kind::NetCreate => "net_create",
            Kind::NetList => "net_list",
            Kind::NetDelete => "net_delete",
            Kind::Delete => "delete",
            Kind::Start => "start",
            Kind::Kill => "kill",
            Kind::Stop => "stop",
            Kind::ExecCreate => "exec_create",
            Kind::ArchivePut => "archive_put",
            Kind::ArchiveGet => "archive_get",
            Kind::ExecStart => "exec_start",
            Kind::ExecInspect => "exec_inspect",
        }
    }

    /// Calls whose JSON body is checked and re-serialised before it is sent on.
    pub fn has_json_body(self) -> bool {
        matches!(self, Kind::Create | Kind::ExecCreate | Kind::NetCreate | Kind::ExecStart)
    }
}

/// What to do with one request: `kind` names the call, `cid`/`eid`/`net` what it is about.
#[derive(Debug)]
pub struct Plan {
    pub kind: Kind,
    pub target: String,
    pub cid: Option<String>,
    pub eid: Option<String>,
    pub net: Option<String>,
}

impl Plan {
    fn new(kind: Kind, target: &str) -> Plan {
        Plan { kind, target: target.to_string(), cid: None, eid: None, net: None }
    }
}

pub fn is_hex_id(s: &str) -> bool {
    (12..=64).contains(&s.len()) && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// `kern-ci-` followed by 1 to 100 of `A-Z a-z 0-9 _ . -`.
pub fn is_ci_name(s: &str) -> bool {
    s.strip_prefix("kern-ci-").is_some_and(|r| {
        (1..=100).contains(&r.len()) && r.bytes().all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
    })
}

fn is_alias(s: &str) -> bool {
    let b = s.as_bytes();
    (1..=63).contains(&b.len())
        && b[0].is_ascii_alphanumeric()
        && b.iter().all(|c| c.is_ascii_alphanumeric() || b"_-".contains(c))
}

fn percent_decode(s: &str, plus_is_space: bool) -> Result<String, Denied> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        match b[i] {
            b'%' => {
                let hex = |c: Option<&u8>| c.and_then(|c| (*c as char).to_digit(16));
                match (hex(b.get(i + 1)), hex(b.get(i + 2))) {
                    (Some(h), Some(l)) => out.push((h * 16 + l) as u8),
                    _ => return Err(bad("Bad percent encoding.")),
                }
                i += 3;
                continue;
            }
            b'+' if plus_is_space => out.push(b' '),
            c => out.push(c),
        }
        i += 1;
    }
    String::from_utf8(out).map_err(|_| bad("Bad percent encoding."))
}

/// Like Python's `quote()`: everything but unreserved characters and `/` is escaped.
fn percent_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"_.-~/".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

/// The query as ordered pairs. Only the listed options, each at most once: Docker reads the first of
/// a repeated option, so a repeat could slip a second value past a check of the other one.
fn query(qs: &str, allowed: &[&str]) -> Result<Vec<(String, String)>, Denied> {
    let mut out: Vec<(String, String)> = Vec::new();
    for field in qs.split('&').filter(|f| !f.is_empty()) {
        let (k, v) = field.split_once('=').unwrap_or((field, ""));
        let (k, v) = (percent_decode(k, true)?, percent_decode(v, true)?);
        if !allowed.contains(&k.as_str()) || out.iter().any(|(seen, _)| *seen == k) {
            return Err(forbid("That query option is not allowed."));
        }
        out.push((k, v));
    }
    Ok(out)
}

fn get<'a>(q: &'a [(String, String)], key: &str) -> Option<&'a str> {
    q.iter().find(|(k, _)| k == key).map(|(_, v)| v.as_str())
}

/// The `filters` option with the CI label forced in, so only CI objects are ever listed.
fn ci_filters(q: &[(String, String)]) -> Result<String, Denied> {
    let raw = get(q, "filters").filter(|s| !s.is_empty()).unwrap_or("{}");
    let mut flt: Map<String, Value> = serde_json::from_str(raw).map_err(|_| bad("Bad filters."))?;
    flt.insert("label".into(), Value::Array(vec![Value::String(format!("{LABEL}=1"))]));
    Ok(percent_encode(&Value::Object(flt).to_string()))
}

fn strip_version(path: &str) -> &str {
    let Some(rest) = path.strip_prefix("/v") else { return path };
    let Some(slash) = rest.find('/') else { return path };
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    match rest[..slash].split_once('.') {
        Some((a, b)) if digits(a) && digits(b) => &rest[slash..],
        _ => path,
    }
}

/// Decide whether a request is one the CI runner makes.
pub fn plan(method: &str, target: &str) -> Result<Plan, Denied> {
    // Origin form only, printable ASCII only, no fragment.
    if !target.starts_with('/')
        || target.starts_with("//")
        || !target.bytes().all(|b| b.is_ascii_graphic() && b != b'#')
    {
        return Err(bad("Bad request target."));
    }
    let (raw_path, qs) = target.split_once('?').unwrap_or((target, ""));
    // Docker's router cleans paths, so refuse anything it could read differently from us.
    if percent_decode(raw_path, false)?[1..].split('/').any(|s| matches!(s, "" | "." | "..")) {
        return Err(bad("Bad request path."));
    }
    let path = strip_version(raw_path);
    let refused = || forbid(format!("{method} {raw_path} is not allowed through the CI Docker guard."));
    let seg: Vec<&str> = path[1..].split('/').collect();

    let plan = match (method, seg.as_slice()) {
        ("GET" | "HEAD", ["_ping"]) => Plan::new(Kind::Ping, target),
        ("GET", ["images", .., "json"]) if seg.len() >= 3 => Plan::new(Kind::Image, target),
        ("POST", ["images", "create"]) => {
            let q = query(qs, &["fromImage", "tag", "platform"])?;
            if get(&q, "fromImage").unwrap_or("").is_empty() {
                return Err(bad("An image to pull is required."));
            }
            Plan::new(Kind::Pull, target)
        }
        ("POST", ["containers", "create"]) => {
            let q = query(qs, &["name"])?;
            if get(&q, "name").is_some_and(|n| !is_ci_name(n)) {
                return Err(forbid("Container names must start with kern-ci-."));
            }
            Plan::new(Kind::Create, target)
        }
        ("GET", ["containers", "json"]) => {
            let q = query(qs, &["all", "filters"])?;
            let mut parts: Vec<String> =
                q.iter().filter(|(k, _)| k != "filters").map(|(k, v)| format!("{k}={}", percent_encode(v))).collect();
            parts.push(format!("filters={}", ci_filters(&q)?));
            Plan::new(Kind::List, &format!("/containers/json?{}", parts.join("&")))
        }
        ("POST", ["networks", "create"]) => {
            query(qs, &[])?;
            Plan::new(Kind::NetCreate, target)
        }
        ("GET", ["networks"]) => {
            let q = query(qs, &["filters"])?;
            Plan::new(Kind::NetList, &format!("/networks?filters={}", ci_filters(&q)?))
        }
        ("DELETE", ["networks", n]) if is_hex_id(n) || is_ci_name(n) => {
            query(qs, &[])?;
            Plan { net: Some(n.to_string()), ..Plan::new(Kind::NetDelete, target) }
        }
        ("DELETE", ["containers", c]) if is_hex_id(c) => {
            query(qs, &["force", "v"])?;
            Plan { cid: Some(c.to_string()), ..Plan::new(Kind::Delete, target) }
        }
        (m, ["containers", c, what]) if is_hex_id(c) => {
            let kind = match (m, *what) {
                ("POST", "start") => {
                    query(qs, &[])?;
                    Kind::Start
                }
                ("POST", "kill") | ("POST", "stop") => {
                    query(qs, &["signal", "t"])?;
                    if *what == "kill" {
                        Kind::Kill
                    } else {
                        Kind::Stop
                    }
                }
                ("POST", "exec") => {
                    query(qs, &[])?;
                    Kind::ExecCreate
                }
                ("PUT", "archive") | ("GET", "archive") => {
                    let q = query(qs, &["path"])?;
                    if get(&q, "path") != Some(if m == "PUT" { "/" } else { WORKDIR }) {
                        return Err(forbid("That path is not allowed."));
                    }
                    if m == "PUT" {
                        Kind::ArchivePut
                    } else {
                        Kind::ArchiveGet
                    }
                }
                _ => return Err(refused()),
            };
            Plan { cid: Some(c.to_string()), ..Plan::new(kind, target) }
        }
        (m, ["exec", e, what]) if is_hex_id(e) => {
            let kind = match (m, *what) {
                ("POST", "start") => Kind::ExecStart,
                ("GET", "json") => Kind::ExecInspect,
                _ => return Err(refused()),
            };
            query(qs, &[])?;
            Plan { eid: Some(e.to_string()), ..Plan::new(kind, target) }
        }
        _ => return Err(refused()),
    };
    Ok(plan)
}

fn object(raw: &[u8], what: &str) -> Result<Map<String, Value>, Denied> {
    match serde_json::from_slice::<Value>(raw) {
        Ok(Value::Object(m)) => Ok(m),
        Ok(_) => Err(bad(format!("The {what} spec must be an object."))),
        Err(_) => Err(bad(format!("The {what} spec is not JSON."))),
    }
}

fn only_keys(m: &Map<String, Value>, allowed: &[&str], what: &str) -> Result<(), Denied> {
    match m.keys().find(|k| !allowed.contains(&k.as_str())) {
        Some(k) => Err(forbid(format!("{what} not allowed: {k}"))),
        None => Ok(()),
    }
}

fn strings<'a>(v: &'a Value, what: &str, limit: usize) -> Result<Vec<&'a str>, Denied> {
    v.as_array()
        .filter(|a| a.len() <= limit)
        .and_then(|a| a.iter().map(Value::as_str).collect::<Option<Vec<_>>>())
        .ok_or_else(|| bad(format!("{what} must be a list of strings.")))
}

/// An optional object: absent and null both mean empty.
fn optional_object(m: &Map<String, Value>, key: &str) -> Result<Map<String, Value>, Denied> {
    match m.get(key) {
        None | Some(Value::Null) => Ok(Map::new()),
        Some(Value::Object(o)) => Ok(o.clone()),
        Some(_) => Err(bad(format!("{key} must be an object."))),
    }
}

fn ci_labels(spec: &Map<String, Value>) -> Result<Value, Denied> {
    let mut labels = optional_object(spec, "Labels")?;
    if !labels.values().all(Value::is_string) {
        return Err(bad("Labels must map strings to strings."));
    }
    labels.insert(LABEL.into(), Value::String("1".into()));
    Ok(Value::Object(labels))
}

fn bytes_of(m: Map<String, Value>) -> Vec<u8> {
    Value::Object(m).to_string().into_bytes()
}

/// Validate a container-create body and return the (re-serialised) body to send on.
pub fn clean_create(raw: &[u8]) -> Result<Vec<u8>, Denied> {
    let mut spec = object(raw, "container")?;
    only_keys(
        &spec,
        &["Image", "Entrypoint", "Cmd", "WorkingDir", "Labels", "Env", "HostConfig", "Healthcheck", "NetworkingConfig"],
        "Container option",
    )?;
    if !spec.get("Image").and_then(Value::as_str).is_some_and(|i| !i.is_empty() && !i.starts_with('-')) {
        return Err(bad("A container needs an image."));
    }
    for k in ["Entrypoint", "Cmd", "Env"] {
        if let Some(v) = spec.get(k) {
            strings(v, k, 100_000)?;
        }
    }
    if spec.get("WorkingDir").is_some_and(|v| !v.is_string()) {
        return Err(bad("WorkingDir must be a string."));
    }
    let labels = ci_labels(&spec)?;

    let mut host = optional_object(&spec, "HostConfig")?;
    only_keys(&host, &["Memory", "NetworkMode"], "Host option")?;
    if host.get("Memory").is_some_and(|v| v.as_u64().is_none()) {
        return Err(bad("Memory must be a number of bytes."));
    }
    let mode: Option<String> = match host.get("NetworkMode") {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) if !matches!(s.split(':').next(), Some("host" | "container" | "ns")) => Some(s.clone()),
        Some(_) => return Err(forbid("That network mode is not allowed.")),
    };

    match spec.get("Healthcheck") {
        None | Some(Value::Null) => {}
        Some(Value::Object(hc)) => {
            only_keys(hc, &["Test", "Interval", "Timeout", "Retries", "StartPeriod"], "Healthcheck option")?;
            for (k, v) in hc {
                if k == "Test" {
                    strings(v, "Healthcheck.Test", 100_000)?;
                } else if v.as_u64().is_none() {
                    return Err(bad(format!("Healthcheck.{k} must be a number.")));
                }
            }
        }
        Some(_) => return Err(forbid("Healthcheck option not allowed.")),
    }

    match spec.get("NetworkingConfig") {
        None | Some(Value::Null) => {}
        Some(nc) => {
            // Only: the job's own kern-ci network (the one in NetworkMode), with aliases for service names.
            let (net, ep) = nc
                .as_object()
                .filter(|o| o.len() == 1)
                .and_then(|o| o.get("EndpointsConfig"))
                .and_then(Value::as_object)
                .filter(|e| e.len() == 1)
                .and_then(|e| e.iter().next())
                .ok_or_else(|| forbid("NetworkingConfig must name exactly one network."))?;
            if !is_ci_name(net) || mode.as_deref() != Some(net.as_str()) {
                return Err(forbid("Containers may only join their own kern-ci network."));
            }
            let ep = ep.as_object().ok_or_else(|| forbid("Network option not allowed."))?;
            only_keys(ep, &["Aliases"], "Network option")?;
            if let Some(a) = ep.get("Aliases") {
                if !strings(a, "Aliases", 10)?.iter().all(|a| is_alias(a)) {
                    return Err(bad("Invalid network alias."));
                }
            }
        }
    }

    host.insert("Privileged".into(), Value::Bool(false));
    host.insert("PidsLimit".into(), Value::from(PIDS_LIMIT));
    spec.insert("Labels".into(), labels);
    spec.insert("HostConfig".into(), Value::Object(host));
    Ok(bytes_of(spec))
}

/// A network for one job's services: a bridge named kern-ci-*, labelled, nothing else.
pub fn clean_network(raw: &[u8]) -> Result<Vec<u8>, Denied> {
    let spec = object(raw, "network")?;
    only_keys(&spec, &["Name", "Driver", "Labels"], "Network option")?;
    let name = spec
        .get("Name")
        .and_then(Value::as_str)
        .filter(|n| is_ci_name(n))
        .ok_or_else(|| forbid("Network names must start with kern-ci-."))?;
    if spec.get("Driver").is_some_and(|d| d.as_str() != Some("bridge")) {
        return Err(forbid("Only bridge networks are allowed."));
    }
    let mut out = Map::new();
    out.insert("Name".into(), Value::from(name));
    out.insert("Driver".into(), Value::from("bridge"));
    out.insert("Labels".into(), ci_labels(&spec)?);
    Ok(bytes_of(out))
}

pub fn clean_exec(raw: &[u8]) -> Result<Vec<u8>, Denied> {
    let spec = object(raw, "exec")?;
    only_keys(
        &spec,
        &["AttachStdout", "AttachStderr", "AttachStdin", "Tty", "WorkingDir", "Env", "Cmd", "User"],
        "Exec option",
    )?;
    for k in ["Cmd", "Env"] {
        if let Some(v) = spec.get(k) {
            strings(v, k, 100_000)?;
        }
    }
    Ok(bytes_of(spec))
}

/// Starting an exec: attached only. A detached start leaves the connection open for more requests.
pub fn clean_exec_start(raw: &[u8]) -> Result<Vec<u8>, Denied> {
    let spec = object(raw, "exec start")?;
    only_keys(&spec, &["Detach", "Tty"], "Exec option")?;
    if spec.get("Detach").is_some_and(|v| v != &Value::Bool(false)) || spec.get("Tty").is_some_and(|v| !v.is_boolean())
    {
        return Err(forbid("Only attached exec starts are allowed."));
    }
    Ok(bytes_of(spec))
}

pub fn clean_body(kind: Kind, raw: &[u8]) -> Result<Vec<u8>, Denied> {
    match kind {
        Kind::Create => clean_create(raw),
        Kind::ExecCreate => clean_exec(raw),
        Kind::NetCreate => clean_network(raw),
        Kind::ExecStart => clean_exec_start(raw),
        _ => Err(bad("This call takes no body.")),
    }
}
