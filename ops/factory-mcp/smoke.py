#!/usr/bin/env python3.11
"""smoke.py -- the Factory MCP end-to-end smoke check (C12, factory-mcp task 03).

    smoke.py <base_url> <token_file>

1. `/health` answers 200 with `status == "ok"` (no token needed, C5).
2. `/mcp` with no token answers 401.
3. With the token: the MCP `initialize`, `notifications/initialized`,
   `tools/list` (expecting the twelve tool names) and `tools/call
   get_factory_map` with no arguments.

It speaks streamable HTTP: JSON-RPC POSTs to `/mcp` with `Accept:
application/json, text/event-stream`, a JSON or SSE response body, and the
`Mcp-Session-Id` header carried from `initialize` (the shape
ops/factory-mcp/tests/http.rs pins).

The `tools/call` step asserts a well-formed result, not `isError == false`:
until task 04 lands, `get_factory_map` is a stub that answers the C9
placeholder, and this script must pass against that build too.

Exits 0 only when every step passes. It never prints the token.

Standard library only. Run by ops/check-host.sh against the live server; its
offline unit test is ops/tests/test_factory_mcp_smoke.py.
"""

import json
import sys
import urllib.error
import urllib.request

PROTOCOL_VERSION = "2025-06-18"

# C10's twelve tools. `tools/list` must answer exactly these names.
TOOLS = {
    "get_factory_map",
    "list_runs",
    "get_run",
    "get_run_routing",
    "get_scorecard",
    "get_queue",
    "get_pools",
    "get_scheduler",
    "list_issues",
    "get_precheck",
    "cancel_run",
    "set_pool_drain",
}

TIMEOUT = 10


class SmokeError(Exception):
    """One failed step. The message never carries the token."""


def _messages(body):
    """The JSON-RPC messages in a response body: plain JSON, or SSE `data:` lines."""
    body = body.strip()
    if not body:
        return []
    if body.startswith("{"):
        return [json.loads(body)]
    messages = []
    for line in body.splitlines():
        if line.startswith("data:"):
            try:
                messages.append(json.loads(line[len("data:"):].strip()))
            except ValueError:
                continue
    return messages


class Mcp:
    """A minimal streamable-HTTP MCP client, enough for the smoke steps."""

    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.token = token
        self.session = None
        self.protocol = PROTOCOL_VERSION
        self.next_id = 0

    def post(self, message, token=True):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if token and self.token is not None:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session is not None:
            headers["Mcp-Session-Id"] = self.session
            headers["MCP-Protocol-Version"] = self.protocol
        request = urllib.request.Request(
            f"{self.base}/mcp",
            data=json.dumps(message).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return response.status, response.headers, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read().decode()
        except urllib.error.URLError as error:
            raise SmokeError(f"POST /mcp: {error.reason}") from None

    def rpc(self, method, params=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        status, headers, body = self.post(message)
        if status != 200:
            raise SmokeError(f"{method}: HTTP {status}")
        session = headers.get("Mcp-Session-Id")
        if session:
            self.session = session
        for reply in _messages(body):
            if isinstance(reply, dict) and "id" in reply:
                return reply
        raise SmokeError(f"{method}: no response message in the body")

    def initialize(self):
        reply = self.rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "factory-mcp-smoke", "version": "0"},
            },
        )
        version = reply.get("result", {}).get("protocolVersion")
        if isinstance(version, str):
            self.protocol = version
        status, _, _ = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if status not in (200, 202):
            raise SmokeError(f"notifications/initialized: HTTP {status}")
        return reply


def _step_health(base):
    request = urllib.request.Request(f"{base.rstrip('/')}/health")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            status, body = response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read().decode()
    except urllib.error.URLError as error:
        raise SmokeError(f"GET /health: {error.reason}") from None
    if status != 200:
        raise SmokeError(f"GET /health: HTTP {status}")
    try:
        parsed = json.loads(body)
    except ValueError:
        raise SmokeError("GET /health: the body is not JSON") from None
    if parsed.get("status") != "ok":
        raise SmokeError(f"GET /health: status is {parsed.get('status')!r}, not 'ok'")


def _step_unauthenticated(base):
    probe = Mcp(base, token=None)
    status, headers, _ = probe.post(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, token=False
    )
    if status != 401:
        raise SmokeError(f"/mcp with no token: HTTP {status}, expected 401")
    if headers.get("WWW-Authenticate") != "Bearer":
        raise SmokeError("/mcp with no token: no 'WWW-Authenticate: Bearer' header")


def _step_authenticated(base, token):
    mcp = Mcp(base, token)
    reply = mcp.initialize()
    if "result" not in reply:
        raise SmokeError(f"initialize: no result in {sorted(reply)}")
    reply = mcp.rpc("tools/list", {})
    tools = reply.get("result", {}).get("tools")
    if not isinstance(tools, list):
        raise SmokeError("tools/list: no tools in the result")
    names = {tool.get("name") for tool in tools}
    if names != TOOLS:
        missing = sorted(TOOLS - names)
        extra = sorted(name for name in names - TOOLS if name)
        raise SmokeError(f"tools/list: expected the twelve tools (missing {missing}, extra {extra})")
    reply = mcp.rpc("tools/call", {"name": "get_factory_map", "arguments": {}})
    result = reply.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("content"), list):
        raise SmokeError("tools/call get_factory_map: no result with content")


def main(argv):
    if len(argv) != 2:
        print("usage: smoke.py <base_url> <token_file>", file=sys.stderr)
        return 2
    base, token_file = argv
    try:
        with open(token_file, encoding="utf-8") as handle:
            token = handle.read().strip()
    except OSError as error:
        print(f"FAIL  cannot read the token file {token_file}: {error.strerror}", file=sys.stderr)
        return 1
    if not token:
        print(f"FAIL  the token file {token_file} is empty", file=sys.stderr)
        return 1
    steps = [
        ("ok    /health answers status ok", "/health", lambda: _step_health(base)),
        ("ok    /mcp with no token is 401", "/mcp auth", lambda: _step_unauthenticated(base)),
        ("ok    initialize, tools/list (12 tools), tools/call get_factory_map",
         "the MCP handshake", lambda: _step_authenticated(base, token)),
    ]
    for label, name, step in steps:
        try:
            step()
        except SmokeError as error:
            print(f"FAIL  {name}: {error}", file=sys.stderr)
            return 1
        print(label)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
