"""Tests for ops/factory-mcp/smoke.py, standard library only.

A stub streamable-HTTP server stands in for the Factory MCP server: it answers
`/health`, refuses `/mcp` without the bearer token, and speaks the MCP
handshake over both response body forms (SSE for `initialize`, plain JSON for
the rest), so the smoke script's parsing of each is exercised offline.

    python3.11 -m unittest discover -s ops/tests
"""
import contextlib
import importlib.util
import io
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "factory_mcp_smoke", HERE.parent / "factory-mcp" / "smoke.py"
)
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)

TOKEN = "smoke-test-token-0123456789abcdef"

TOOL_NAMES = sorted(smoke.TOOLS)


class Stub:
    """What the stub server answers, so each test can bend one thing."""

    def __init__(self):
        self.health = {"status": "ok", "version": "0.1.0"}
        self.health_status = 200
        self.token = TOKEN
        self.tools = list(TOOL_NAMES)
        self.call_is_error = False
        # What the server saw, for the assertions.
        self.session_headers = []
        self.protocol_headers = []


def make_handler(stub):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, body=b"", headers=()):
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                if stub.health_status != 200:
                    self._send(stub.health_status)
                    return
                self._send(200, json.dumps(stub.health).encode(),
                           [("Content-Type", "application/json")])
            else:
                self._send(404)

        def do_POST(self):
            if self.path != "/mcp":
                self._send(404)
                return
            if self.headers.get("Authorization") != f"Bearer {stub.token}":
                self._send(401, headers=[("WWW-Authenticate", "Bearer")])
                return
            stub.session_headers.append(self.headers.get("Mcp-Session-Id"))
            stub.protocol_headers.append(self.headers.get("MCP-Protocol-Version"))
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = message.get("method")
            if method == "notifications/initialized":
                self._send(202)
                return
            if method == "initialize":
                reply = {"jsonrpc": "2.0", "id": message["id"], "result": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "factory-mcp", "version": "0.1.0"},
                }}
                # The SSE body form, to exercise that half of the parser.
                body = f"event: message\ndata: {json.dumps(reply)}\n\n".encode()
                self._send(200, body, [
                    ("Content-Type", "text/event-stream"),
                    ("Mcp-Session-Id", "stub-session-1"),
                ])
                return
            if method == "tools/list":
                result = {"tools": [
                    {"name": name, "description": name, "inputSchema": {"type": "object"}}
                    for name in stub.tools
                ]}
            elif method == "tools/call":
                assert message["params"]["name"] == "get_factory_map"
                assert message["params"]["arguments"] == {}
                result = {
                    "content": [{"type": "text", "text": '{"sections":[]}'}],
                    "isError": stub.call_is_error,
                }
            else:
                self._send(400)
                return
            # The plain-JSON body form for everything after initialize.
            body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})
            self._send(200, body.encode(), [("Content-Type", "application/json")])

    return Handler


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.stub = Stub()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.stub))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.token_file = Path(self.tmp.name) / "factory-mcp.token"
        self.token_file.write_text(TOKEN + "\n")

    def run_smoke(self, base=None, token_file=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = smoke.main([base or self.base, str(token_file or self.token_file)])
        return code, out.getvalue(), err.getvalue()

    def test_the_happy_path_exits_zero_over_both_body_forms(self):
        code, out, err = self.run_smoke()
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("/health", out)
        self.assertIn("401", out)
        self.assertIn("get_factory_map", out)

    def test_the_session_and_protocol_headers_are_carried_after_initialize(self):
        code, _, _ = self.run_smoke()
        self.assertEqual(code, 0)
        # initialize itself sends no session header; every request after it does.
        self.assertEqual(self.stub.session_headers[0], None)
        self.assertTrue(all(h == "stub-session-1" for h in self.stub.session_headers[1:]))
        self.assertTrue(all(h == "2025-06-18" for h in self.stub.protocol_headers[1:]))

    def test_an_is_error_tool_result_fails(self):
        # Since task 04, get_factory_map is real: an isError result is a FAIL.
        self.stub.call_is_error = True
        code, _, err = self.run_smoke()
        self.assertEqual(code, 1)
        self.assertIn("isError", err)

    def test_the_token_is_never_printed(self):
        for bend in (lambda: None, lambda: setattr(self.stub, "token", "another-token")):
            bend()
            code, out, err = self.run_smoke()
            self.assertNotIn(TOKEN, out + err)
            self.assertNotIn(TOKEN, repr(code))

    def test_a_missing_tool_fails(self):
        self.stub.tools = TOOL_NAMES[:-1]
        code, _, err = self.run_smoke()
        self.assertEqual(code, 1)
        self.assertIn("tools/list", err)

    def test_a_rejected_token_fails(self):
        self.stub.token = "the-server-has-a-different-token"
        code, _, err = self.run_smoke()
        self.assertEqual(code, 1)
        self.assertIn("HTTP 401", err)

    def test_a_bad_health_answer_fails(self):
        self.stub.health = {"status": "down"}
        code, _, err = self.run_smoke()
        self.assertEqual(code, 1)
        self.assertIn("/health", err)
        self.stub.health_status = 500
        self.stub.health = {"status": "ok"}
        code, _, _ = self.run_smoke()
        self.assertEqual(code, 1)

    def test_a_missing_token_file_fails_naming_the_file(self):
        missing = Path(self.tmp.name) / "no-such.token"
        code, _, err = self.run_smoke(token_file=missing)
        self.assertEqual(code, 1)
        self.assertIn(str(missing), err)

    def test_an_empty_token_file_fails_naming_the_file(self):
        self.token_file.write_text("")
        code, _, err = self.run_smoke()
        self.assertEqual(code, 1)
        self.assertIn(str(self.token_file), err)

    def test_an_unreachable_server_fails(self):
        code, _, err = self.run_smoke(base="http://127.0.0.1:1")
        self.assertEqual(code, 1)
        self.assertIn("/health", err)

    def test_usage_is_exit_2(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(smoke.main([]), 2)
        self.assertIn("usage", err.getvalue())


if __name__ == "__main__":
    unittest.main()
