# Deploying to the server after a merge to `main`

`AGENTS.md`, *Deploying*, has the summary. `ops/deploy-host.sh` is the procedure: its header
lists every step and what it copies, and each `step_*` function holds the commands to run by
hand when `make` cannot. `make help` lists the targets. This file holds what the script does
not say: why each step is shaped the way it is.

## What `make deploy` does

`make deploy` runs every step except the fabro `compose up`, then the host-matches-repo check
(`make verify-host`). It refuses a checkout that is dirty or not at `origin/main`
(`ALLOW_DIRTY=1` overrides). It rebuilds the scheduler, the factory MCP server and the profile
images only when their inputs changed since the last successful build, judged by an rsync
itemize plus a git-tree-hash stamp in `~/.fabro-deploy-stamps/` on the host (`FORCE=1` rebuilds
anyway, `SKIP_IMAGES=1` skips the images). `make compose-up CONFIRM=1` is the only target that
restarts fabro, and a restart fails every in-flight run.

**Workflow changes need no deploy.** Every automation resolves `.fabro/workflows/**` from
`main` at fire time, so a merged graph or prompt is live on the next run. Two files under
`.fabro/` are the exceptions in each direction:

- `backlog/scripts/discord-notify.sh` is called by the hooks from inside the container, by
  absolute path, so a change to it needs `make deploy-notify`.
- `backlog/scripts/fire-pr-review.sh` is **not** deployed by `deploy-scripts`. The host's
  `~/bin/fabro-fire-pr-review.sh` is a read-only wrapper that runs the copy on `origin/main`, so
  a change is live the moment it is pushed. Never copy the script over the wrapper.

**`ops/` changes do need one.** Nothing syncs that tree; the host keeps its own copies.

## Why each step is shaped the way it is

- **The rsync before every `--build` is load-bearing.** The compose services build from
  `./scheduler` and `./factory-mcp`, resolved relative to the compose file, so the tree has to
  sit beside it on the host. The host tree is whatever was last copied there, and `--build`
  alone happily rebuilds an older one.
- **`up -d --build --no-deps <service>` names one service** and never recreates fabro. A plain
  `docker compose up -d` does, and fails every in-flight run.
- **The scheduler reads its credentials from `~/fabro/scheduler.env`**, never `~/fabro/.env`
  (which holds fabro's `SESSION_SECRET`). Without `GITHUB_TOKEN` the queue is empty and the page
  says so; without `FABRO_API_TOKEN` every dispatch answers 503 and `/health` reports
  `fabro.configured: false`. `ops/README.md`, *Secrets*, creates the file. A GitHub token without
  `issues: write` makes every dispatch fail.
- **The scheduler image carries `git`**, which is how it fetches `.fabro/` from `main` at
  dispatch time. That is why the build is not optional.
- **The factory MCP step dies without `~/fabro/factory-mcp.env`.** `ops/README.md`, *The factory
  MCP server*, creates it, and the Mac's `~/.fabro-deploy/factory-mcp.token`, which `make
  check-host`'s smoke step reads.
- **The profile images are a build, not a file copy.** `build-images.sh` clones each target repo
  on the host, warms its caches from its own lockfiles, and gates the result on an offline cache
  check plus a live run of the repo's `.fabro/setup.sh`. A failed build leaves the previous image
  tagged and in use. It also runs `cargo test` and the musl build of `fabro-io`, so three trees
  are synced, in order: the profile images, the crate (`~/fabro-io`, which `build-images.sh`
  reads to name the expected version), then the output schemas (`~/fabro-io-schemas`, which the
  crate's `cargo test` compiles; the build fails without them rather than skip the test).
- **The operator scripts go to `~/bin`** (`BIN_SCRIPTS` in `deploy-host.sh`) so that an incident
  that starts with an ssh session does not also need a git clone. No automation runs them.
- **Provisioning is create-if-absent.** `ops/provision-server-state.sh` never rewrites a row;
  drift is reported (exit 2) and reconciled by hand.

A compose file change takes effect only on `docker compose up -d`, which restarts fabro: that is
`make compose-up CONFIRM=1`, never part of `make deploy`. A scheduler code or `repos.toml` change
takes effect through `make deploy-scheduler`.

## The auto-merge kill switch

The host auto-merge switch is a server variable, so flipping it needs no deploy and no restart;
it takes effect on the next run. Neither form undoes a merge that already happened.

```sh
# one repo
FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 \
  ./ops/fabro-auto-merge-switch.sh andrewthetechie/<repo> off
# all four
FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 \
  ./ops/fabro-auto-merge-switch.sh host off
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T fabro fabro variable get FABRO_AUTO_MERGE'
```

## Upgrading the fabro binary

**A separate, rehearsed act, never part of a routine deploy.** The image tag is pinned by
`FABRO_VERSION` in `~/fabro/.env` because an upgrade applies SQLite migrations that the previous
binary then refuses to start against, which makes rollback a database restore rather than a tag
change. `ops/README.md` has the runbook and the current known-bad version; `docs/fabro-upgrade/`
holds the series, and `docs/fabro-upgrade/02-rehearsal.md` is the template for rehearsing on a
copy first.
