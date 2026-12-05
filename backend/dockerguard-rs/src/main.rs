//! `kern-docker-guard` serves; `kern-docker-guard --health` checks a running one.

#![forbid(unsafe_code)]

use std::env;
use std::process::ExitCode;

use kern_docker_guard::proxy;

fn main() -> ExitCode {
    let var = |name: &str, default: &str| env::var(name).unwrap_or_else(|_| default.to_string());
    let listen = var("KERN_DOCKER_GUARD_SOCKET", "/run/kern-docker/docker.sock");
    let upstream = var("KERN_DOCKER_UPSTREAM", "/var/run/docker.sock");
    match env::args().nth(1).as_deref() {
        Some("--health") => match proxy::health(&listen) {
            Ok(true) => ExitCode::SUCCESS,
            _ => ExitCode::FAILURE,
        },
        None => match proxy::bind(&listen) {
            Ok(listener) => {
                eprintln!("INFO kern.ci.guard: CI Docker guard listening on {listen}, forwarding to {upstream}");
                proxy::serve(listener, proxy::Upstream::new(&upstream));
                ExitCode::SUCCESS
            }
            Err(e) => {
                eprintln!("ERROR kern.ci.guard: cannot listen on {listen}: {e}");
                ExitCode::FAILURE
            }
        },
        Some(other) => {
            eprintln!("unknown argument {other:?} (only --health)");
            ExitCode::FAILURE
        }
    }
}
