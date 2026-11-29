# The Factory MCP server (ADR 0035, docs/plans/factory-mcp/).
#
# Built by `docker compose up -d --build factory-mcp` from ~/fabro/, where this
# directory is rsynced to ~/fabro/factory-mcp/ and so has to sit beside the
# compose file: `build.context` is resolved relative to it.
#
# Two stages, so the runtime image is a static musl binary on `scratch`: no
# shell, no libc, no CA bundle (the HTTP client's TLS is rustls with the
# embedded webpki roots, C4), and nothing to log in to.
#
# The target is x86_64 because the fabro host is. musl-tools is native-only,
# so a local build on an arm64 Mac needs the platform flag:
#   docker build --platform linux/amd64 ops/factory-mcp

FROM rust:1.98.1-trixie AS builder

RUN apt-get update \
 && apt-get install -y --no-install-recommends musl-tools \
 && rm -rf /var/lib/apt/lists/* \
 && rustup target add x86_64-unknown-linux-musl

WORKDIR /app
COPY . .

# BuildKit cache mounts keep the registry and the target dir between builds, so
# a source edit does not re-download or re-compile every dependency. The mounts
# are not part of the image, so the binary is copied out in the same layer.
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/app/target \
    cargo build --release --locked --target x86_64-unknown-linux-musl \
 && cp target/x86_64-unknown-linux-musl/release/factory-mcp /factory-mcp

FROM scratch
COPY --from=builder /factory-mcp /usr/local/bin/factory-mcp
USER 65532:65532
ENTRYPOINT ["factory-mcp"]
CMD ["serve"]
