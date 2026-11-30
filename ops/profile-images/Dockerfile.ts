# fabro-ts:local -- sandbox profile image for the `ts` environment
# (the three womens-fantasy-sports automations).
#
#   built by build-images.sh; see Dockerfile.python for why the context matters

FROM oven/bun:1.4.5

# ---------------------------------------------------------------------------
# Locale -- see common.env.md
# ---------------------------------------------------------------------------
# The base images set no locale, so every sandbox ran under POSIX/C: initdb baked
# an SQL_ASCII cluster, and psycopg 3 on it returns raw bytes for text and fails
# its first version query. womens-fantasy-sports' backend suite failed Validate
# that way on 2026-09-25. C.UTF-8 ships with glibc; no locales package needed.
ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PGCLIENTENCODING=UTF8

ARG GH_VERSION=2.100.0
# backend/pyproject.toml: requires-python >=3.14,<4.0. compose.yml's `db` service
# is postgres:18, and backup-bats.yml pins the same fixture image.
ARG PYTHON_VERSION=3.14
ARG PG_MAJOR=18
# .github/workflows/test-frontend.yml sets up node-version: 26 and bun-version: 1.4.5
# (the base tag above). Both moved with the repository's Renovate round, 2026-11-29.
ARG NODE_VERSION=26.13.1

# ---------------------------------------------------------------------------
# Toolchain
# ---------------------------------------------------------------------------
# Bun is the package manager and runs the scripts, but vitest needs real Node.
# Its bin is `#!/usr/bin/env node`, and with no `node` on PATH `bun run` puts its
# own node shim there, so vitest runs on Bun's runtime. Since vitest 5.0.1
# (Dependabot #1317, 2026-10-02) jsdom's EventTarget check then fails and every
# test file errors in worker setup: "[vitest-pool]: Failed to start forks worker
# ... 'addEventListener' called on an object that is not a valid instance of
# EventTarget". The repository's CI hit the same thing and added setup-node 24
# (#1318). Without Node here, every womens-fantasy-sports validate failed and
# wfs#1300 died on the rework ladder. Node comes from the official tarball, the
# same way as in Dockerfile.rust-node; .tar.gz because this base has no xz.
#
# uv and Python are NEW: this image had neither, so womens-fantasy-sports's
# `.fabro/ci.sh` could not touch the backend at all and says so --
# "Backend pytest is excluded here because it requires Postgres + Python 3.14".
#
# ripgrep: pebble's system prompt tells the model to prefer `rg`, and with no rg
# every such shell call failed with exit 127 (docs/coder-tweaks
# result-2026-10-03.txt). The native grep tool and `fabro-code search` use it too.
#
# libatomic1: Node 26's Linux binaries link libatomic.so.1, and this base carries no
# compiler that would pull it in.
RUN apt-get update && apt-get install -y --no-install-recommends \
      git jq curl ca-certificates gnupg sqlite3 ripgrep libatomic1 \
  && curl -LsSf https://astral.sh/uv/install.sh | sh \
  && curl -fsSL -o /tmp/gh.tgz "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_linux_amd64.tar.gz" \
  && tar -xzf /tmp/gh.tgz -C /usr/local --strip-components=1 && rm /tmp/gh.tgz \
  && curl -fsSL -o /tmp/node.tgz "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.gz" \
  && tar -xzf /tmp/node.tgz -C /usr/local --strip-components=1 \
       --exclude='*/CHANGELOG.md' --exclude='*/README.md' --exclude='*/LICENSE' \
  && rm /tmp/node.tgz \
  && node -v && rg --version \
  && rm -rf /var/lib/apt/lists/*

# ---------------------------------------------------------------------------
# Codegraph -- the code index backend (ADR 0014 / docs/code-context C5)
# ---------------------------------------------------------------------------
# Pinned by version and sha256; `codegraph upgrade` and the upstream install.sh
# (which resolves "latest" at build time) are never used. The tarball is
# codegraph-linux-x64/bin/codegraph after stripping one top-level directory.
# The environment keeps it quiet and offline -- no telemetry, no update check,
# no `codegraph install` writes into a repository's AGENTS.md.
ARG CODEGRAPH_VERSION=1.6.0
ARG CODEGRAPH_SHA256=de3391f79ed42622d937e6cd5b7642a7ea8bb7d1473607e80b879ba73ef216b0
ENV CODEGRAPH_TELEMETRY=0 DO_NOT_TRACK=1 CODEGRAPH_NO_UPDATE_CHECK=1
RUN curl -fsSL -o /tmp/cg.tgz "https://github.com/colbymchenry/codegraph/releases/download/v${CODEGRAPH_VERSION}/codegraph-linux-x64.tar.gz" \
 && echo "${CODEGRAPH_SHA256}  /tmp/cg.tgz" | sha256sum -c - \
 && mkdir -p /opt/codegraph && tar -xzf /tmp/cg.tgz -C /opt/codegraph --strip-components=1 \
 && rm /tmp/cg.tgz && ln -s /opt/codegraph/bin/codegraph /usr/local/bin/codegraph \
 && codegraph --version

# ---------------------------------------------------------------------------
# PostgreSQL 18 -- see Dockerfile.python-node for why it lives in the image
# ---------------------------------------------------------------------------
# 18, not 17: compose.yml's `db` service is postgres:18, and backup-bats.yml notes
# that "pg_dump refuses to dump a server newer" than the client, so a lower major
# here would break the backup tests specifically.
RUN install -d /usr/share/postgresql-common/pgdg \
  && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
       https://www.postgresql.org/media/keys/ACCC4CF8.asc \
  && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" \
       > /etc/apt/sources.list.d/pgdg.list \
  && apt-get update \
  && apt-get install -y --no-install-recommends "postgresql-${PG_MAJOR}" "postgresql-client-${PG_MAJOR}" \
  && rm -rf /var/lib/apt/lists/*

COPY fabro-pg-ensure.sh /usr/local/bin/fabro-pg-ensure
RUN chmod +x /usr/local/bin/fabro-pg-ensure

ENV PGDATA=/var/lib/postgresql/fabro
RUN mkdir -p "$PGDATA" && chown postgres:postgres "$PGDATA" && chmod 0700 "$PGDATA" \
  && su postgres -s /bin/sh -c "/usr/lib/postgresql/${PG_MAJOR}/bin/initdb -D '$PGDATA' -U postgres --auth=trust --auth-host=trust --encoding=UTF8 --locale=C.UTF-8" >/dev/null \
  && echo "postgres ${PG_MAJOR} cluster initialised at $PGDATA"

# ---------------------------------------------------------------------------
# Cache layout -- see common.env.md
# ---------------------------------------------------------------------------
ENV PATH=/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    UV_PYTHON_DOWNLOADS=true \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    UV_CACHE_DIR=/opt/cache/uv \
    UV_LINK_MODE=copy \
    BUN_INSTALL_CACHE_DIR=/opt/cache/bun

RUN uv python install "${PYTHON_VERSION}" && uv python list --only-installed

# ---------------------------------------------------------------------------
# Warm the caches from the repository's own lockfiles
# ---------------------------------------------------------------------------
# FOUR install roots, because this repository has four: a bun workspace at the
# root, a second bun workspace under site/, a uv project under backend/, and a
# root uv project whose dev group carries the lint toolchain (prek, zizmor,
# ansible-lint). The root one is easy to miss -- its pyproject has no [project]
# table at all, only [dependency-groups] -- and missing it left a 60 MB manylinux
# zizmor wheel being downloaded on every run.
# --no-install-workspace, not --no-install-project: the latter skips only the
# ROOT project, so in a uv workspace it still tries to build every member -- and
# a manifest-only context has no source to build them from. womens-fantasy-sports
# has `backend` as a workspace member and failed exactly that way:
#   error: Failed to build `app @ file:///tmp/warm/repo/backend`
#   cause: Call to `hatchling.build.build_editable` failed
# On a repository that is not a workspace the two flags behave identically.
COPY warm/ /tmp/warm/
RUN cd /tmp/warm/repo \
  && bun install --frozen-lockfile --ignore-scripts \
  && rm -rf node_modules \
  && if [ -f site/bun.lock ]; then cd /tmp/warm/repo/site && bun install --frozen-lockfile --ignore-scripts && rm -rf node_modules; fi \
  && if [ -f /tmp/warm/repo/backend/pyproject.toml ]; then cd /tmp/warm/repo/backend && uv sync --frozen --no-install-workspace && rm -rf .venv; fi \
  && if [ -f /tmp/warm/repo/uv.lock ]; then cd /tmp/warm/repo && uv sync --frozen --no-install-workspace && rm -rf .venv; fi \
  && sh /tmp/warm/warm-build-backend.sh /tmp/warm/repo \
  && rm -rf /tmp/warm /tmp/buildreqs \
  && du -sh /opt/cache/* /opt/uv-python

# The wrapper agents call instead of codegraph directly (docs/code-context C2).
COPY fabro-code /usr/local/bin/fabro-code
RUN chmod +x /usr/local/bin/fabro-code
COPY fabro-test /usr/local/bin/fabro-test
RUN chmod +x /usr/local/bin/fabro-test
COPY fabro-io /usr/local/bin/fabro-io
RUN chmod +x /usr/local/bin/fabro-io