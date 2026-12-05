# The docker-guard service (docker-compose.yml). Its own image, so only this service needs Rust.
FROM rust:1-slim-trixie AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN cargo build --release --locked

FROM debian:trixie-slim
RUN useradd --system --uid 10001 --user-group --no-create-home kern
COPY --from=build /src/target/release/kern-docker-guard /usr/local/bin/kern-docker-guard
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
