//! A narrow door to the Docker socket for the CI worker.
//!
//! SECURITY: whoever can talk to /var/run/docker.sock is root on the host. The CI worker handles job
//! output and artifacts from code you did not write, so it must not hold that socket. Only this small
//! service does: it listens on its own unix socket, which is the one the worker is given, and passes
//! on only the handful of calls the CI runner makes (notes/ci_runner.py).
//!
//! Every request sent to Docker is rebuilt here from checked parts; no client bytes are passed on
//! except a body of the declared length for an archive upload.

#![forbid(unsafe_code)]

pub mod policy;
pub mod proxy;
