# Host deploys. The logic lives in ops/deploy-host.sh; these targets only name its
# steps. Workflow changes need no deploy: automations read .fabro/workflows from
# `main` at fire time. Run a deploy after a push that touches ops/ or
# .fabro/workflows/backlog/scripts/.
#
# Variables, on the command line or in the environment:
#   HOST=andrew@10.10.0.32  FORCE=1  ALLOW_DIRTY=1  SKIP_IMAGES=1  CONFIRM=1
# See the header of ops/deploy-host.sh for what each one does.

DEPLOY := ./ops/deploy-host.sh
CHECK := ./ops/check.sh
CHECK_HOST := ./ops/check-host.sh

.DEFAULT_GOAL := help
.PHONY: help check check-fast check-host hooks deploy deploy-notify deploy-scripts \
	deploy-compose deploy-scheduler deploy-mcp deploy-images provision verify-host compose-up

help:
	@echo "make check            offline gates that must pass before any push (gate tests, manifest, profiles, unittest, toml, payload, graph invariants, cargo, onboarding tool)"
	@echo "make check-fast       make check without the gate tests, ops/test-gates.sh (~10s; what the pre-push hook runs)"
	@echo "make check-host       host gates that need the LAN + container: routing schemas, fabro validate on every package vs the BASELINE table (opt-in)"
	@echo "make hooks            install the pre-push hook (git config core.hooksPath ops/hooks)"
	@echo "make deploy            every step below except compose-up, then verify-host"
	@echo "make deploy-notify     discord-notify.sh into the fabro container"
	@echo "make deploy-scripts    operator scripts into ~/bin"
	@echo "make deploy-compose    copy docker-compose.yaml (does not apply it to fabro)"
	@echo "make deploy-scheduler  rsync + rebuild the scheduler if its tree changed"
	@echo "make deploy-mcp        rsync + rebuild the factory MCP server if its tree changed"
	@echo "make deploy-images     rsync + rebuild the profile images if their inputs changed"
	@echo "make provision         create any missing automation or server variable"
	@echo "make verify-host       diff every host copy against this checkout"
	@echo "make compose-up CONFIRM=1   apply the compose file to fabro (fails in-flight runs)"

check:
	$(CHECK)

check-fast:
	CHECK_SHELL=never $(CHECK)

check-host:
	$(CHECK_HOST)

hooks:
	@git config core.hooksPath ops/hooks && echo "pre-push hook installed (core.hooksPath=ops/hooks); a push now runs make check-fast"

deploy:
	$(DEPLOY) all

deploy-notify:
	$(DEPLOY) notify

deploy-scripts:
	$(DEPLOY) scripts

deploy-compose:
	$(DEPLOY) compose

deploy-scheduler:
	$(DEPLOY) scheduler

deploy-mcp:
	$(DEPLOY) mcp

deploy-images:
	$(DEPLOY) images

provision:
	$(DEPLOY) provision

verify-host:
	$(DEPLOY) verify

compose-up:
	$(DEPLOY) compose-up
