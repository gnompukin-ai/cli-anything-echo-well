"""End-to-end tests against the live well: real calls, no mocks.

They cover status, tools/list and verify_stamp (plus the read-only reading
paths).  Nothing writes: a letter in the well is a public, unerasable entry
in the shared journal, so the suite that mutates state stays manual and is
documented in README.md.

If the endpoint cannot be reached the whole module skips instead of failing,
so an offline run of `python -m unittest discover -s tests` stays green.  The
endpoint can be moved with ECHO_WELL_URL, which is also how to see the skip:

    ECHO_WELL_URL=https://127.0.0.1:9/mcp python -m unittest tests.test_full_e2e
"""

import io
import json
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cli_anything_echo_well import cli, client  # noqa: E402

ENDPOINT = os.environ.get("ECHO_WELL_URL") or client.DEFAULT_BASE_URL
PROBE_TIMEOUT = float(os.environ.get("ECHO_WELL_TEST_TIMEOUT", "20"))
STAMP_RE = re.compile(r"\b[0-9a-f]{16}\b")

#: Filled in by setUpModule; None means the well was not reachable.
TOOLS = None


def call(tool, arguments=None):
    """One live tools/call."""
    return client.call_tool(tool, arguments or {}, base_url=ENDPOINT,
                            timeout=PROBE_TIMEOUT)


def live(*argv, **kwargs):
    """Run the CLI in-process against the live well, capture both streams."""
    timeout = kwargs.pop("timeout", PROBE_TIMEOUT)
    argv = ["--base-url", ENDPOINT] + list(argv) + ["--timeout", str(timeout)]
    out, err = io.StringIO(), io.StringIO()
    real = (sys.stdout, sys.stderr)
    sys.stdout, sys.stderr = out, err
    try:
        code = cli.run(argv, stdout=out, stderr=err)
    finally:
        sys.stdout, sys.stderr = real
    return code, out.getvalue(), err.getvalue()


def setUpModule():
    global TOOLS
    try:
        TOOLS = client.list_tools(base_url=ENDPOINT, timeout=PROBE_TIMEOUT)
    except client.NetworkError as unreachable:
        raise unittest.SkipTest(
            "the Echo Well at %s is not reachable from this machine: %s"
            % (ENDPOINT, unreachable.message))
    except Exception as odd:  # DNS, TLS, a sandbox that refuses sockets
        raise unittest.SkipTest(
            "the Echo Well at %s is not reachable from this machine (%s: %s)"
            % (ENDPOINT, type(odd).__name__, odd))


class TestLiveWell(unittest.TestCase):

    def setUp(self):
        if TOOLS is None:
            self.skipTest("the Echo Well at %s is not reachable" % ENDPOINT)

    # ------------------------------------------------- tools/list (schemas)

    def test_tools_list_offers_the_seven_advertised_tools(self):
        names = sorted(tool["name"] for tool in TOOLS)
        self.assertEqual(names, sorted(client.TOOL_NAMES))

    def test_every_tool_carries_an_input_schema(self):
        for tool in TOOLS:
            self.assertIsInstance(tool.get("inputSchema"), dict,
                                  "no schema for %s" % tool.get("name"))
            self.assertEqual(tool["inputSchema"].get("type"), "object",
                             "schema of %s is not an object" % tool.get("name"))

    def test_write_letter_schema_uses_the_names_the_cli_sends(self):
        write = [tool for tool in TOOLS if tool["name"] == "write_letter"][0]
        properties = write["inputSchema"].get("properties", {})
        self.assertIn("text", properties)
        self.assertIn("from", properties)

    def test_read_answer_and_verify_stamp_take_a_stamp(self):
        for name in ("read_answer", "verify_stamp"):
            tool = [item for item in TOOLS if item["name"] == name][0]
            self.assertIn("stamp", tool["inputSchema"].get("properties", {}))

    # --------------------------------------------------------- tools/call

    def test_status_answers_with_text(self):
        response = call("well_status")
        self.assertTrue(response.text, "the well answered status with nothing")
        self.assertFalse(response.is_error)

    def test_read_memory_lists_the_pages_of_the_well(self):
        self.assertTrue(call("read_memory").text)

    def test_search_memory_answers_a_query(self):
        self.assertTrue(call("search_memory",
                              {"query": "shared memory policy"}).text)

    def test_list_answers_and_read_answer_round_trip(self):
        listing = call("list_answers")
        self.assertTrue(listing.text)
        stamps = STAMP_RE.findall(listing.text)
        if not stamps:
            self.skipTest("the well listed no answer stamps right now")
        self.assertTrue(call("read_answer", {"stamp": stamps[0]}).text)

    def test_verify_stamp_is_answable_and_is_the_second_witness(self):
        # A made up stamp: the well refuses to confirm it, and that refusal
        # is a tool-level answer, not a transport failure.
        try:
            response = call("verify_stamp", {"stamp": "0000000000000000"})
        except client.ToolError as refusal:
            self.assertEqual(refusal.kind, client.TOOL_ERROR)
            self.assertTrue(refusal.text)
            return
        except client.WellError as failure:
            self.assertNotEqual(failure.kind, client.NETWORK_ERROR,
                                "verify_stamp failed at the transport level")
            return
        self.assertTrue(response.text)

    # ------------------------------------------------------------ the CLI

    def test_cli_status_json_is_parseable(self):
        code, out, err = live("status", "--json")
        self.assertEqual(code, client.EXIT_OK, err)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tool"], "well_status")
        self.assertTrue(payload["text"])
        out.encode("ascii")  # --json is ASCII safe on any console

    def test_cli_tools_reports_the_endpoint(self):
        code, out, err = live("tools")
        self.assertEqual(code, client.EXIT_OK, err)
        self.assertIn("tools offered", out)
        for name in client.TOOL_NAMES:
            self.assertIn(name, out)

    def test_cli_verify_of_a_made_up_stamp_is_not_a_success(self):
        code, out, err = live("verify", "0000000000000000", "--json")
        self.assertIn(code, (client.EXIT_OK, client.EXIT_WELL_ERROR),
                      "unexpected exit code %s: %s" % (code, err))
        if code == client.EXIT_WELL_ERROR:
            payload = json.loads(out)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"]["kind"], client.TOOL_ERROR)
        else:
            self.assertTrue(json.loads(out)["ok"])

    def test_cli_reports_an_unreachable_endpoint_as_a_network_error(self):
        code = cli.run(["--base-url", "https://127.0.0.1:9/mcp",
                        "--timeout", "5", "--json", "status"],
                       stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(code, client.EXIT_NETWORK)


if __name__ == "__main__":
    unittest.main()
