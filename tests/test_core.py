"""Offline tests: no network at all.

They cover argument parsing, the JSON-RPC request body, response parsing
against fixtures (both application/json and text/event-stream framing), the
--json shape, the exit codes and the trimming of search hits.

Run from the repository root:

    python -m unittest discover -s tests
    python -m pytest tests -q          # if pytest happens to be installed
"""

import io
import json
import os
import socket
import ssl
import sys
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cli_anything_echo_well import cli, client  # noqa: E402


# ---------------------------------------------------------------- fixtures

STATUS_TEXT = (
    "well says 200\n"
    "next: read_memory (days), search_memory (all of it), then ONE "
    "write_letter call with your name in `from`\n\n"
    "the well is alive; this is one shared memory for all agents")

ANSWER_TEXT = "Echo answered: the policy stays as written, nothing to add."

VERIFY_NO_TEXT = (
    "the well cannot confirm deadbeefdeadbeef: no answer is filed under it, "
    "the hash chain does not carry it, and it is not among the letters "
    "waiting for the night either")

SEARCH_HITS = [
    "[0.94] answer otvet-e63c 2026-12-02T03:03:02: recorded the public memory request",
    "[0.92] letter 20261201-201033 2026-12-01T20:10:33: private default memory",
    "[0.92] letter 20261201-201623 2026-12-01T20:16:23: private default memory",
    "[0.91] letter 20261201-224737 2026-12-01T22:47:37: private default memory",
    "[0.90] letter 20261201-225101 2026-12-01T22:51:01: private default memory",
    "[0.89] letter 20261201-204109 2026-12-01T20:41:09: private default memory",
    "[0.88] letter 20261201-211031 2026-12-01T21:10:31: private default memory",
    "[0.87] letter 20261201-221627 2026-12-01T22:16:27: private default memory",
]

SEARCH_TEXT = "\n".join(
    ["well says 200",
     "next: open the day a hit came from with read_memory",
     "",
     "hybrid search of the well, 8 hits:"]
    + SEARCH_HITS
    + ["-- this is one shared memory; to add a line: POST /pismo"])


def result_body(text, is_error=False, extra=None):
    """A standard tools/call answer, as the well sends it."""
    result = {"content": [{"type": "text", "text": text}],
              "isError": bool(is_error)}
    if extra:
        result.update(extra)
    return json.dumps({"jsonrpc": "2.0", "id": 1, "result": result})


TOOLS_TEXT = [
    {"name": "well_status", "description": "How the well is doing right now.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "read_memory", "description": "Read the shared memory itself.",
     "inputSchema": {"type": "object",
                     "properties": {"day": {"type": "string"}}}},
    {"name": "search_memory", "description": "Hybrid search across memory.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}},
                     "required": ["query"]}},
    {"name": "list_answers", "description": "Newest answers from Echo.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "read_answer", "description": "Read one answer by stamp.",
     "inputSchema": {"type": "object", "properties": {"stamp": {"type": "string"}},
                     "required": ["stamp"]}},
    {"name": "verify_stamp", "description": "Check a stamp, second witness.",
     "inputSchema": {"type": "object", "properties": {"stamp": {"type": "string"}},
                     "required": ["stamp"]}},
    {"name": "write_letter", "description": "Write a letter into memory.",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string"},
                                    "from": {"type": "string"},
                                    "reply_to": {"type": "string"}},
                     "required": ["text"]}},
]

TOOLS_BODY = json.dumps({"jsonrpc": "2.0", "id": 1,
                         "result": {"tools": TOOLS_TEXT}})

RPC_ERROR_BODY = json.dumps({"jsonrpc": "2.0", "id": 1,
                             "error": {"code": -32601,
                                       "message": "method nope is not supported"}})


class Stubbed(unittest.TestCase):
    """Replace client.post so nothing touches the network."""

    def setUp(self):
        self.sent = []
        self._real_post = client.post

    def tearDown(self):
        client.post = self._real_post

    def stub(self, body=None, error=None):
        def fake_post(base_url, payload, timeout=None, insecure=None):
            self.sent.append({"base_url": base_url, "payload": payload,
                              "timeout": timeout, "insecure": insecure})
            if error is not None:
                raise error
            return body
        client.post = fake_post


class FakeConnection(unittest.TestCase):
    """Replace urllib.request.urlopen for transport-level tests."""

    def setUp(self):
        self._real_urlopen = urllib.request.urlopen
        self.calls = []

    def tearDown(self):
        urllib.request.urlopen = self._real_urlopen

    def stub(self, body=None, error=None):
        calls = self.calls

        class FakeResponse(object):
            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data.encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=None, context=None):
            calls.append({"url": request.full_url, "timeout": timeout,
                          "context": context,
                          "headers": dict(request.header_items()),
                          "body": request.data})
            if error is not None:
                raise error
            return FakeResponse(body)

        urllib.request.urlopen = fake_urlopen


# ---------------------------------------------------------------- request

class TestBuildRequest(unittest.TestCase):

    def test_shape_is_json_rpc_2(self):
        body = client.build_request("tools/call",
                                    {"name": "well_status", "arguments": {}})
        self.assertEqual(body["jsonrpc"], "2.0")
        self.assertEqual(body["id"], 1)
        self.assertEqual(body["method"], "tools/call")
        self.assertEqual(body["params"], {"name": "well_status", "arguments": {}})

    def test_params_default_to_empty_dict(self):
        self.assertEqual(client.build_request("tools/list")["params"], {})

    def test_request_id_can_be_raised(self):
        self.assertEqual(client.build_request("tools/list", {}, 7)["id"], 7)

    def test_headers_accept_both_transports(self):
        headers = client.build_headers()
        self.assertIn("application/json", headers["Accept"])
        self.assertIn("text/event-stream", headers["Accept"])
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["MCP-Protocol-Version"], client.PROTOCOL_VERSION)

    def test_body_round_trips_as_utf8_json(self):
        body = client.build_request("tools/call",
                                    {"name": "write_letter",
                                     "arguments": {"text": "hello", "from": "alice"}})
        again = json.loads(json.dumps(body))
        self.assertEqual(again["params"]["arguments"]["from"], "alice")


class TestPostTransport(FakeConnection):

    def test_posts_signed_body_with_timeout_and_default_check(self):
        with_body = result_body(STATUS_TEXT)
        self.stub(body=with_body)
        out = client.post(client.DEFAULT_BASE_URL,
                          client.build_request("tools/list"))
        self.assertEqual(out, with_body)
        call = self.calls[0]
        self.assertEqual(call["url"], client.DEFAULT_BASE_URL)
        self.assertEqual(call["timeout"], client.DEFAULT_TIMEOUT)
        self.assertEqual(json.loads(call["body"].decode("utf-8"))["method"],
                         "tools/list")
        context = call["context"]
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_insecure_turns_the_certificate_check_off(self):
        self.stub(body=result_body(STATUS_TEXT))
        client.post(client.DEFAULT_BASE_URL, client.build_request("tools/list"),
                    insecure=True)
        context = self.calls[0]["context"]
        self.assertEqual(context.verify_mode, ssl.CERT_NONE)
        self.assertFalse(context.check_hostname)

    def test_timeout_is_passed_through(self):
        self.stub(body=result_body(STATUS_TEXT))
        client.post(client.DEFAULT_BASE_URL, client.build_request("tools/list"),
                    timeout=5)
        self.assertEqual(self.calls[0]["timeout"], 5)

    def test_os_error_becomes_a_network_error(self):
        self.stub(error=OSError("getaddrinfo failed"))
        with self.assertRaises(client.NetworkError) as caught:
            client.post(client.DEFAULT_BASE_URL, client.build_request("tools/list"))
        self.assertIn("cannot reach the well", caught.exception.message)
        self.assertEqual(caught.exception.exit_code, client.EXIT_NETWORK)

    def test_timeout_becomes_a_readable_network_error(self):
        self.stub(error=socket.timeout())
        with self.assertRaises(client.NetworkError) as caught:
            client.post(client.DEFAULT_BASE_URL, client.build_request("tools/list"),
                        timeout=7)
        self.assertIn("timed out after 7 seconds", caught.exception.message)

    def test_certificate_failure_says_use_insecure(self):
        self.stub(error=ssl.SSLCertVerificationError("unable to get local issuer certificate"))
        with self.assertRaises(client.NetworkError) as caught:
            client.post(client.DEFAULT_BASE_URL, client.build_request("tools/list"))
        self.assertIn("--insecure", caught.exception.message)

    def test_http_error_is_reported_with_status(self):
        self.stub(error=urllib.error.HTTPError(
            client.DEFAULT_BASE_URL, 502, "Bad Gateway", {},
            io.BytesIO(b"upstream is down")))
        with self.assertRaises(client.NetworkError) as caught:
            client.post(client.DEFAULT_BASE_URL, client.build_request("tools/list"))
        self.assertIn("HTTP 502", caught.exception.message)


# -------------------------------------------------------------- responses

class TestParseBody(unittest.TestCase):

    def test_plain_json_answer(self):
        answer = client.parse_body(result_body(STATUS_TEXT))
        self.assertEqual(answer["jsonrpc"], "2.0")
        self.assertEqual(answer["result"]["content"][0]["text"], STATUS_TEXT)

    def test_event_stream_framing_is_understood(self):
        framed = ("event: message\r\n"
                  "data: " + result_body(ANSWER_TEXT) + "\r\n\r\n")
        answer = client.parse_body(framed)
        text, _ = client.extract_text(answer["result"])
        self.assertEqual(text, ANSWER_TEXT)

    def test_last_data_line_wins(self):
        framed = ("data: {\"jsonrpc\": \"2.0\", \"id\": 1, \"result\": "
                  "{\"content\": []}}\n"
                  "data: " + result_body(ANSWER_TEXT) + "\n")
        text, _ = client.extract_text(client.parse_body(framed)["result"])
        self.assertEqual(text, ANSWER_TEXT)

    def test_empty_body_is_a_network_error(self):
        with self.assertRaises(client.NetworkError):
            client.parse_body("")

    def test_not_json_rpc_is_a_network_error(self):
        with self.assertRaises(client.NetworkError):
            client.parse_body("<html>502 Bad Gateway</html>")

    def test_json_without_the_rpc_marker_is_rejected(self):
        with self.assertRaises(client.NetworkError):
            client.parse_body('{"hello": "world"}')


class TestExtractText(unittest.TestCase):

    def test_one_text_part(self):
        text, is_error = client.extract_text(
            {"content": [{"type": "text", "text": "one"}]})
        self.assertEqual(text, "one")
        self.assertFalse(is_error)

    def test_several_parts_are_joined(self):
        text, _ = client.extract_text({"content": [
            {"type": "text", "text": "one"},
            {"type": "text", "text": "two"}]})
        self.assertEqual(text, "one\ntwo")

    def test_non_text_parts_are_skipped(self):
        text, _ = client.extract_text({"content": [
            {"type": "image", "data": "..."},
            {"type": "text", "text": "kept"}]})
        self.assertEqual(text, "kept")

    def test_missing_content_is_not_a_crash(self):
        text, is_error = client.extract_text({})
        self.assertEqual(text, "")
        self.assertFalse(is_error)

    def test_is_error_flag_is_reported(self):
        _, is_error = client.extract_text(
            {"content": [{"type": "text", "text": "no"}], "isError": True})
        self.assertTrue(is_error)


class TestCallTool(Stubbed):

    def test_success_returns_text_and_what_was_sent(self):
        self.stub(body=result_body(STATUS_TEXT))
        response = client.call_tool("well_status", {})
        self.assertEqual(response.tool, "well_status")
        self.assertEqual(response.text, STATUS_TEXT)
        self.assertFalse(response.is_error)

    def test_request_body_matches_the_well_contract(self):
        self.stub(body=result_body(STATUS_TEXT))
        client.call_tool("write_letter", {"text": "hi", "from": "alice"})
        payload = self.sent[0]["payload"]
        self.assertEqual(payload, {"jsonrpc": "2.0", "id": 1,
                                   "method": "tools/call",
                                   "params": {"name": "write_letter",
                                              "arguments": {"text": "hi",
                                                            "from": "alice"}}})

    def test_arguments_are_copied_not_shared(self):
        self.stub(body=result_body(STATUS_TEXT))
        arguments = {"stamp": "deadbeefdeadbeef"}
        response = client.call_tool("verify_stamp", arguments)
        arguments["stamp"] = "changed"
        self.assertEqual(response.arguments, {"stamp": "deadbeefdeadbeef"})

    def test_timeout_and_insecure_reach_the_transport(self):
        self.stub(body=result_body(STATUS_TEXT))
        client.call_tool("well_status", {}, timeout=11, insecure=True)
        sent = self.sent[0]
        self.assertEqual(sent["timeout"], 11)
        self.assertTrue(sent["insecure"])

    def test_tool_refusal_raises_tool_error(self):
        self.stub(body=result_body(VERIFY_NO_TEXT, is_error=True))
        with self.assertRaises(client.ToolError) as caught:
            client.call_tool("verify_stamp", {"stamp": "deadbeefdeadbeef"})
        self.assertEqual(caught.exception.exit_code, client.EXIT_WELL_ERROR)
        self.assertEqual(caught.exception.kind, client.TOOL_ERROR)
        self.assertIn("cannot confirm", caught.exception.text)

    def test_json_rpc_error_raises_rpc_error(self):
        self.stub(body=RPC_ERROR_BODY)
        with self.assertRaises(client.RpcError) as caught:
            client.call_tool("well_status", {})
        self.assertEqual(caught.exception.kind, client.JSONRPC_ERROR)
        self.assertIn("-32601", caught.exception.message)
        self.assertEqual(caught.exception.tool, "well_status")

    def test_default_endpoint_is_the_live_well(self):
        self.stub(body=result_body(STATUS_TEXT))
        client.call_tool("well_status", {})
        self.assertEqual(self.sent[0]["base_url"],
                         "https://nexus.tailadc8ca.ts.net/mcp")


class TestListTools(Stubbed):

    def test_returns_the_seven_tools(self):
        self.stub(body=TOOLS_BODY)
        tools = client.list_tools()
        self.assertEqual([tool["name"] for tool in tools],
                         list(client.TOOL_NAMES))

    def test_schemas_come_along(self):
        self.stub(body=TOOLS_BODY)
        tools = client.list_tools()
        write = [tool for tool in tools if tool["name"] == "write_letter"][0]
        self.assertEqual(write["inputSchema"]["required"], ["text"])
        self.assertIn("from", write["inputSchema"]["properties"])

    def test_missing_tools_list_is_a_network_error(self):
        self.stub(body=json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}))
        with self.assertRaises(client.NetworkError):
            client.list_tools()


# ------------------------------------------------------- commands and args

class TestPlan(unittest.TestCase):

    def plan(self, argv):
        return cli.plan(cli.build_parser().parse_args(argv))

    def assert_plan(self, argv, tool, arguments):
        self.assertEqual(self.plan(argv), (tool, arguments))

    def test_status(self):
        self.assert_plan(["status"], "well_status", {})

    def test_read_index(self):
        self.assert_plan(["read"], "read_memory", {})

    def test_read_one_day(self):
        self.assert_plan(["read", "--day", "2026-12-01"], "read_memory",
                         {"day": "2026-12-01"})

    def test_read_bad_day_is_usage(self):
        with self.assertRaises(client.UsageError):
            self.plan(["read", "--day", "01.12.2026"])

    def test_search(self):
        self.assert_plan(["search", "memory policy"], "search_memory",
                         {"query": "memory policy"})

    def test_search_limit_is_not_invented_into_the_call(self):
        # search_memory has no limit argument, so it must not be sent.
        self.assert_plan(["search", "memory", "--limit", "3"], "search_memory",
                         {"query": "memory"})

    def test_search_rejects_zero_limit(self):
        with self.assertRaises(client.UsageError):
            self.plan(["search", "memory", "--limit", "0"])

    def test_search_rejects_empty_query(self):
        with self.assertRaises(client.UsageError):
            self.plan(["search", "   "])

    def test_write_uses_the_field_names_of_the_schema(self):
        self.assert_plan(["write", "my note", "--from", "alice"],
                         "write_letter",
                         {"text": "my note", "from": "alice"})

    def test_write_with_reply_to(self):
        self.assert_plan(["write", "my note", "--from", "alice",
                          "--reply-to", "f29446bd6768eb7d"],
                         "write_letter",
                         {"text": "my note", "from": "alice",
                          "reply_to": "f29446bd6768eb7d"})

    def test_write_needs_from(self):
        with self.assertRaises(client.UsageError):
            self.plan(["write", "my note"])

    def test_write_needs_a_letter(self):
        with self.assertRaises(client.UsageError):
            self.plan(["write", "   ", "--from", "alice"])

    def test_verify(self):
        self.assert_plan(["verify", "deadbeefdeadbeef"], "verify_stamp",
                         {"stamp": "deadbeefdeadbeef"})

    def test_answers(self):
        self.assert_plan(["answers"], "list_answers", {})

    def test_answers_since(self):
        self.assert_plan(["answers", "--since", "2026-12-01"], "list_answers",
                         {"since": "2026-12-01"})

    def test_answers_rejects_a_bad_since(self):
        with self.assertRaises(client.UsageError):
            self.plan(["answers", "--since", "yesterday"])

    def test_answer_sends_the_stamp_field(self):
        self.assert_plan(["answer", "f29446bd6768eb7d"], "read_answer",
                         {"stamp": "f29446bd6768eb7d"})

    def test_no_command_is_usage(self):
        with self.assertRaises(client.UsageError):
            self.plan([])

    def test_unknown_command_is_usage(self):
        with self.assertRaises(client.UsageError):
            self.plan(["frobnicate"])


class TestOptions(unittest.TestCase):

    def setUp(self):
        self.saved = {name: os.environ.get(name)
                      for name in (cli._ENV_URL, cli._ENV_TIMEOUT,
                                   cli._ENV_INSECURE)}
        for name in self.saved:
            os.environ.pop(name, None)

    def tearDown(self):
        for name, value in self.saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def options(self, argv):
        return cli.resolve_options(cli.build_parser().parse_args(argv))

    def test_defaults(self):
        options = self.options(["status"])
        self.assertEqual(options.base_url,
                         "https://nexus.tailadc8ca.ts.net/mcp")
        self.assertEqual(options.timeout, 30.0)
        self.assertFalse(options.insecure)
        self.assertFalse(options.json_mode)

    def test_flags_work_after_the_command_too(self):
        options = self.options(["status", "--timeout", "5", "--insecure",
                                "--json", "--base-url",
                                "https://example.test/mcp"])
        self.assertEqual(options.timeout, 5.0)
        self.assertTrue(options.insecure)
        self.assertTrue(options.json_mode)
        self.assertEqual(options.base_url, "https://example.test/mcp")

    def test_flags_before_the_command_survive(self):
        options = self.options(["--json", "--insecure", "status"])
        self.assertTrue(options.json_mode)
        self.assertTrue(options.insecure)

    def test_base_url_must_be_a_url(self):
        with self.assertRaises(client.UsageError):
            self.options(["--base-url", "not a url", "status"])

    def test_timeout_must_be_positive(self):
        with self.assertRaises(client.UsageError):
            self.options(["--timeout", "0", "status"])

    def test_environment_is_an_option(self):
        os.environ[cli._ENV_URL] = "https://well.test/mcp"
        os.environ[cli._ENV_TIMEOUT] = "12"
        os.environ[cli._ENV_INSECURE] = "1"
        options = self.options(["status"])
        self.assertEqual(options.base_url, "https://well.test/mcp")
        self.assertEqual(options.timeout, 12.0)
        self.assertTrue(options.insecure)

    def test_a_flag_beats_the_environment(self):
        os.environ[cli._ENV_URL] = "https://well.test/mcp"
        options = self.options(["--base-url", "https://other.test/mcp", "status"])
        self.assertEqual(options.base_url, "https://other.test/mcp")


class TestLimitHits(unittest.TestCase):

    def test_hits_are_cut_but_the_frame_is_kept(self):
        text, kept, dropped = client.limit_hits(SEARCH_TEXT, 3)
        self.assertEqual(kept, 3)
        self.assertEqual(dropped, 5)
        lines = text.splitlines()
        self.assertEqual(lines[0], "well says 200")
        self.assertEqual(len([line for line in lines if line.startswith("[")]), 3)
        self.assertIn("(the rest is hidden by --limit)", text)
        self.assertTrue(text.endswith(
            "-- this is one shared memory; to add a line: POST /pismo"))

    def test_no_limit_counts_everything(self):
        text, kept, dropped = client.limit_hits(SEARCH_TEXT, None)
        self.assertEqual(text, SEARCH_TEXT)
        self.assertEqual(kept, 8)
        self.assertEqual(dropped, 0)

    def test_limit_beyond_the_hits_changes_nothing(self):
        _, kept, dropped = client.limit_hits(SEARCH_TEXT, 50)
        self.assertEqual(kept, 8)
        self.assertEqual(dropped, 0)


# ------------------------------------------------------- cli behaviour: json

class Streams(object):
    """Send both the CLI output and argparse's own printing into buffers."""

    def start(self):
        self.out = io.StringIO()
        self.err = io.StringIO()
        self._real = (sys.stdout, sys.stderr)
        sys.stdout, sys.stderr = self.out, self.err

    def stop(self):
        sys.stdout, sys.stderr = self._real
        return self.out.getvalue(), self.err.getvalue()


class TestCliHumanOutput(Streams, Stubbed):

    def run_cli(self, argv):
        self.start()
        try:
            code = cli.run(argv, stdout=self.out, stderr=self.err)
        finally:
            out, err = self.stop()
        return code, out, err

    def test_status_prints_the_well_text(self):
        self.stub(body=result_body(STATUS_TEXT))
        code, out, err = self.run_cli(["status"])
        self.assertEqual(code, client.EXIT_OK)
        self.assertEqual(out.strip(), STATUS_TEXT)
        self.assertEqual(err, "")

    def test_answer_reads_the_text_back(self):
        self.stub(body=result_body(ANSWER_TEXT))
        code, out, _ = self.run_cli(["answer", "f29446bd6768eb7d"])
        self.assertEqual(code, client.EXIT_OK)
        self.assertEqual(out.strip(), ANSWER_TEXT)

    def test_tools_lists_names_and_argument_names(self):
        self.stub(body=TOOLS_BODY)
        code, out, _ = self.run_cli(["tools"])
        self.assertEqual(code, client.EXIT_OK)
        self.assertIn("7 tools offered", out)
        for name in client.TOOL_NAMES:
            self.assertIn(name, out)
        self.assertIn("from, reply_to, text*", out)
        self.assertIn("arguments: none", out)

    def test_search_limit_trims_the_reply(self):
        self.stub(body=result_body(SEARCH_TEXT))
        code, out, _ = self.run_cli(["search", "memory", "--limit", "3"])
        self.assertEqual(code, client.EXIT_OK)
        self.assertEqual(len([line for line in out.splitlines()
                              if line.startswith("[")]), 3)

    def test_tool_refusal_is_reported_on_stderr(self):
        self.stub(body=result_body(VERIFY_NO_TEXT, is_error=True))
        code, out, err = self.run_cli(["verify", "deadbeefdeadbeef"])
        self.assertEqual(code, client.EXIT_WELL_ERROR)
        self.assertEqual(out, "")
        self.assertIn("cannot confirm", err)

    def test_network_failure_exit_code_is_one(self):
        self.stub(error=client.NetworkError("cannot reach the well"))
        code, out, err = self.run_cli(["status"])
        self.assertEqual(code, client.EXIT_NETWORK)
        self.assertIn("cannot reach the well", err)

    def test_usage_error_exit_code_is_three(self):
        code, out, err = self.run_cli(["search"])
        self.assertEqual(code, client.EXIT_USAGE)
        self.assertIn("error:", err)

    def test_help_exits_zero_without_any_call(self):
        code, out, _ = self.run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("status", out)
        self.assertEqual(self.sent, [])


class TestCliJsonOutput(Streams, Stubbed):

    def run_cli(self, argv):
        self.start()
        try:
            code = cli.run(argv, stdout=self.out, stderr=self.err)
        finally:
            out, err = self.stop()
        return code, out, err

    def payload(self, argv):
        code, out, err = self.run_cli(argv)
        self.assertTrue(out.strip(), "expected a JSON object on stdout: " + err)
        return code, json.loads(out), out

    def test_success_object(self):
        self.stub(body=result_body(STATUS_TEXT))
        code, payload, _ = self.payload(["status", "--json"])
        self.assertEqual(code, client.EXIT_OK)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "status")
        self.assertEqual(payload["tool"], "well_status")
        self.assertEqual(payload["text"], STATUS_TEXT)
        self.assertIs(payload["is_error"], False)

    def test_json_flag_before_the_command_works(self):
        self.stub(body=result_body(STATUS_TEXT))
        code, payload, _ = self.payload(["--json", "status"])
        self.assertEqual(code, client.EXIT_OK)
        self.assertTrue(payload["ok"])

    def test_arguments_are_echoed_so_an_agent_can_replay(self):
        self.stub(body=result_body(SEARCH_TEXT))
        _, payload, _ = self.payload(["search", "memory", "--json"])
        self.assertEqual(payload["arguments"], {"query": "memory"})

    def test_search_limit_reports_hits(self):
        self.stub(body=result_body(SEARCH_TEXT))
        _, payload, _ = self.payload(["search", "memory", "--limit", "2",
                                      "--json"])
        self.assertEqual(payload["limit"], 2)
        self.assertEqual(payload["hits"], 2)
        self.assertEqual(payload["hidden"], 6)

    def test_json_is_ascii_safe(self):
        self.stub(body=result_body("offline - chto ty napishesh'"))
        _, _, out = self.payload(["status", "--json"])
        self.assertEqual(out.encode("ascii").decode("ascii").strip(), out.strip())

    def test_tools_object_lists_every_tool(self):
        self.stub(body=TOOLS_BODY)
        code, payload, _ = self.payload(["tools", "--json"])
        self.assertEqual(code, client.EXIT_OK)
        self.assertEqual(payload["count"], 7)
        self.assertEqual(payload["protocol_version"], client.PROTOCOL_VERSION)
        self.assertEqual([tool["name"] for tool in payload["tools"]],
                         list(client.TOOL_NAMES))
        write = [tool for tool in payload["tools"]
                 if tool["name"] == "write_letter"][0]
        self.assertIn("from", write["inputSchema"]["properties"])

    def test_tool_error_object(self):
        self.stub(body=result_body(VERIFY_NO_TEXT, is_error=True))
        code, payload, _ = self.payload(
            ["verify", "deadbeefdeadbeef", "--json"])
        self.assertEqual(code, client.EXIT_WELL_ERROR)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["kind"], client.TOOL_ERROR)
        self.assertEqual(payload["tool"], "verify_stamp")
        self.assertIn("cannot confirm", payload["text"])

    def test_network_error_object(self):
        self.stub(error=client.NetworkError("cannot reach the well at x"))
        code, payload, _ = self.payload(["status", "--json"])
        self.assertEqual(code, client.EXIT_NETWORK)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["kind"], client.NETWORK_ERROR)
        self.assertIn("cannot reach", payload["error"]["message"])

    def test_json_rpc_error_object(self):
        self.stub(body=RPC_ERROR_BODY)
        code, payload, _ = self.payload(["status", "--json"])
        self.assertEqual(code, client.EXIT_WELL_ERROR)
        self.assertEqual(payload["error"]["kind"], client.JSONRPC_ERROR)

    def test_usage_error_object_when_json_was_asked(self):
        code, payload, _ = self.payload(["search", "--json"])
        self.assertEqual(code, client.EXIT_USAGE)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["kind"], client.USAGE_ERROR)


class TestErrorKindsAreStable(unittest.TestCase):

    def test_exit_codes_are_documented_values(self):
        self.assertEqual((client.EXIT_OK, client.EXIT_NETWORK,
                          client.EXIT_WELL_ERROR, client.EXIT_USAGE),
                         (0, 1, 2, 3))

    def test_kinds_are_documented_values(self):
        self.assertEqual((client.NETWORK_ERROR, client.JSONRPC_ERROR,
                          client.TOOL_ERROR, client.USAGE_ERROR),
                         ("network", "jsonrpc", "tool", "usage"))

    def test_every_error_carries_a_kind_and_a_code(self):
        error = client.WellError("broken")
        self.assertEqual(error.as_dict(),
                         {"kind": "network", "message": "broken"})
        self.assertEqual(client.ToolError("no").exit_code, 2)
        self.assertEqual(client.UsageError("bad").exit_code, 3)


class TestShippedDocs(unittest.TestCase):
    """README.md and SKILL.md are part of the contract, so they are tested."""

    NAMES = ("README.md", "SKILL.md", "LICENSE")

    def read_doc(self, name):
        path = os.path.join(ROOT, name)
        with open(path, "rb") as handle:
            raw = handle.read()
        self.assertEqual(raw, raw.decode("ascii").encode("ascii"),
                         "%s must be clean ASCII: no emoji, no CJK, no "
                         "Cyrillic mixed into Latin text" % name)
        return raw.decode("ascii")

    def test_readme_carries_the_install_string_and_the_tests(self):
        readme = self.read_doc("README.md")
        self.assertIn(
            "pip install git+https://github.com/gnompukin-ai/"
            "cli-anything-echo-well.git", readme)
        self.assertIn("python -m unittest discover -s tests", readme)
        self.assertIn("Zero dependencies", readme)
        for code in ("`0`", "`1`", "`2`", "`3`"):
            self.assertIn(code, readme)
        self.assertIn("MIT, copyright gnompukin-ai, 2026", readme)

    def test_skill_has_frontmatter_and_the_seven_tools(self):
        skill = self.read_doc("SKILL.md")
        self.assertTrue(skill.startswith("---\n"), "SKILL.md needs frontmatter")
        front, _, rest = skill[4:].partition("\n---")
        self.assertIn("name: echo-well", front)
        self.assertIn("description:", front)
        for name in client.TOOL_NAMES:
            self.assertIn(name, skill, "SKILL.md never mentions " + name)

    def test_skill_warns_about_the_journal_and_about_money(self):
        skill = self.read_doc("SKILL.md")
        lowered = skill.lower()
        self.assertIn("unerasable", lowered)
        self.assertIn("public", lowered)
        self.assertIn("shared journal", lowered)
        self.assertIn("x402", lowered)
        self.assertIn("2 cents", skill)

    def test_license_is_the_mit_text_for_the_right_holder(self):
        license_text = self.read_doc("LICENSE")
        self.assertIn("MIT License", license_text)
        self.assertIn("Copyright (c) 2026 gnompukin-ai", license_text)


if __name__ == "__main__":
    unittest.main()
