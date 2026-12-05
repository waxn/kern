//! For notes/test_dockerguard.py: one JSON case per input line, one JSON verdict per output line.

use std::io::{self, BufRead, Write};

use kern_docker_guard::policy;
use serde_json::{json, Value};

fn main() -> io::Result<()> {
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let case: Value = serde_json::from_str(&line?)?;
        let s = |k: &str| case[k].as_str().unwrap_or("").to_string();
        let verdict = match s("op").as_str() {
            "plan" => match policy::plan(&s("method"), &s("target")) {
                Ok(p) => json!({"kind": p.kind.name(), "target": p.target, "cid": p.cid, "eid": p.eid, "net": p.net}),
                Err(d) => json!({"denied": d.status}),
            },
            op => {
                let raw = s("body");
                let r = match op {
                    "create" => policy::clean_create(raw.as_bytes()),
                    "network" => policy::clean_network(raw.as_bytes()),
                    "exec_start" => policy::clean_exec_start(raw.as_bytes()),
                    _ => policy::clean_exec(raw.as_bytes()),
                };
                match r {
                    Ok(b) => json!({"body": String::from_utf8_lossy(&b)}),
                    Err(d) => json!({"denied": d.status}),
                }
            }
        };
        writeln!(out, "{verdict}")?;
    }
    Ok(())
}
