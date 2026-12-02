"""Transport for the Echo Well (Kolodec Eho) endpoint, standard library only.

The well speaks JSON-RPC 2.0 over streamable HTTP (MCP protocol version
2024-11-05) on one endpoint, POST /mcp.  Every call is answered on its own,
no session id and no initialize handshake is needed, and the body may come
back either as application/json or as text/event-stream, so both shapes are
parsed here.

No third party packages: json, ssl, socket, urllib only.
"""

from __future__ import annotations

import json
import socket
import ssl
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://nexus.tailadc8ca.ts.net/mcp"
DEFAULT_TIMEOUT = 30.0
PROTOCOL_VERSION = "2024-11-05"
CLIENT_NAME = "cli-anything-echo-well"
CLIENT_VERSION = "0.1.0"

#: The well offers exactly these seven tools (tools/list is the authority).
TOOL_NAMES = (
    "well_status",
    "read_memory",
    "search_memory",
    "list_answers",
    "read_answer",
    "verify_stamp",
    "write_letter",
)

# Exit codes: an agent should be able to tell "no well" from "the well said
# no" from "you asked wrong", so each gets its own number.
EXIT_OK = 0
EXIT_NETWORK = 1
EXIT_WELL_ERROR = 2
EXIT_USAGE = 3

#: Error kinds that appear in the --json error object.
NETWORK_ERROR = "network"
JSONRPC_ERROR = "jsonrpc"
TOOL_ERROR = "tool"
USAGE_ERROR = "usage"


class WellError(Exception):
    """A problem the caller must act on: kind plus a process exit code."""

    kind = NETWORK_ERROR
    exit_code = EXIT_NETWORK

    def __init__(self, message, kind=None, exit_code=None, text=None,
                 tool=None, arguments=None):
        Exception.__init__(self, message)
        self.message = message
        if kind is not None:
            self.kind = kind
        if exit_code is not None:
            self.exit_code = exit_code
        # The well's own words, when it had any (kept for --json output).
        self.text = text
        self.tool = tool
        self.arguments = arguments

    def as_dict(self):
        """Machine readable form, used for the error object under --json."""
        return {"kind": self.kind, "message": self.message}


class NetworkError(WellError):
    """Could not reach the well, or what came back was not usable."""

    kind = NETWORK_ERROR
    exit_code = EXIT_NETWORK


class RpcError(WellError):
    """The well answered with a JSON-RPC error object."""

    kind = JSONRPC_ERROR
    exit_code = EXIT_WELL_ERROR


class ToolError(WellError):
    """The well answered, but the tool itself refused (isError is true)."""

    kind = TOOL_ERROR
    exit_code = EXIT_WELL_ERROR


class UsageError(WellError):
    """The command line itself is wrong; nothing was sent to the well."""

    kind = USAGE_ERROR
    exit_code = EXIT_USAGE


class WellResponse(object):
    """One answered call: the tool, what we sent, and the well's text."""

    def __init__(self, tool, arguments, text, is_error=False, raw=None):
        self.tool = tool
        self.arguments = arguments
        self.text = text
        self.is_error = is_error
        self.raw = raw


def build_request(method, params=None, request_id=1):
    """Build a JSON-RPC 2.0 request body."""
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": {} if params is None else params,
    }


def build_headers():
    """Headers for a streamable HTTP call: the spec wants both accept types."""
    return {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "User-Agent": "{0}/{1}".format(CLIENT_NAME, CLIENT_VERSION),
    }


def make_ssl_context(insecure=False):
    """Certificate check on by default; --insecure turns it off.

    The well hangs a funnel certificate on a .ts.net host; on some machines
    the chain is not in the Python trust bundle, so the caller can opt out.
    """
    context = ssl.create_default_context()
    if insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def parse_body(body):
    """Turn a response body into a JSON-RPC object.

    Handles both application/json and text/event-stream framing (the streamable
    HTTP transport may answer with `data: {...}` lines).
    """
    text = (body or "").strip()
    if not text:
        raise NetworkError("the well answered with an empty body")
    try:
        answer = json.loads(text)
    except ValueError:
        answer = _last_sse_object(text)
    if not isinstance(answer, dict) or "jsonrpc" not in answer:
        raise NetworkError(
            "the well answered with something that is not JSON-RPC: {0}".format(
                text[:200]))
    return answer


def _last_sse_object(text):
    """Pick the last JSON payload out of an event-stream body."""
    seen = False
    answer = None
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        chunk = line[5:].strip()
        if not chunk or chunk == "[DONE]":
            continue
        try:
            parsed = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            answer = parsed
            seen = True
    if not seen:
        raise NetworkError(
            "the well answered with something that is not JSON-RPC: {0}".format(
                text[:200]))
    return answer


def post(base_url, payload, timeout=DEFAULT_TIMEOUT, insecure=False):
    """POST one JSON-RPC body and return the response body as text."""
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        base_url, data=data, headers=build_headers(), method="POST")
    try:
        with urllib.request.urlopen(
                request, timeout=timeout,
                context=make_ssl_context(insecure)) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as bad:
        detail = ""
        try:
            detail = bad.read().decode("utf-8", "replace")
        except Exception:
            pass
        suffix = " body: {0}".format(detail[:200]) if detail else ""
        raise NetworkError(
            "the well answered HTTP {0} at {1}{2}".format(bad.code, base_url, suffix))
    except ssl.SSLCertVerificationError as bad:
        raise NetworkError(
            "certificate check failed for {0}: {1}. The chain is probably not in "
            "this Python trust bundle; rerun with --insecure if that is your "
            "setup.".format(base_url, bad))
    except (socket.timeout, TimeoutError):
        raise NetworkError(
            "timed out after {0} seconds waiting for {1}; raise it with "
            "--timeout".format(timeout, base_url))
    except OSError as bad:
        raise NetworkError("cannot reach the well at {0}: {1}".format(base_url, bad))


def unwrap(answer):
    """Return the result object, or raise RpcError for a JSON-RPC error."""
    error = answer.get("error")
    if error:
        raise RpcError("the well refused the request: {0}".format(_error_text(error)))
    result = answer.get("result")
    if not isinstance(result, dict):
        raise NetworkError("the well answered without a JSON-RPC result object")
    return result


def _error_text(error):
    if isinstance(error, dict):
        message = error.get("message") or "no message"
        code = error.get("code")
        if code is None:
            return message
        return "{0} (code {1})".format(message, code)
    return str(error)


def extract_text(result):
    """Join result.content[] text parts; report isError. Returns (text, bool)."""
    parts = []
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
    if not parts:
        structured = result.get("structuredContent")
        if structured is not None:
            parts.append(json.dumps(structured, ensure_ascii=False, sort_keys=True))
    return "\n".join(parts).strip(), bool(result.get("isError"))


def call_tool(tool, arguments=None, base_url=DEFAULT_BASE_URL,
              timeout=DEFAULT_TIMEOUT, insecure=False, request_id=1):
    """tools/call one tool and return a WellResponse.

    Raises NetworkError (exit 1), RpcError (exit 2) or ToolError (exit 2).
    """
    sent = dict(arguments or {})
    payload = build_request(
        "tools/call", {"name": tool, "arguments": sent}, request_id)
    body = post(base_url, payload, timeout=timeout, insecure=insecure)
    answer = parse_body(body)
    try:
        result = unwrap(answer)
    except RpcError as rpc_error:
        rpc_error.tool = tool
        rpc_error.arguments = sent
        raise
    text, is_error = extract_text(result)
    if is_error:
        raise ToolError(
            text or "the well refused the call to {0}".format(tool),
            text=text or None, tool=tool, arguments=sent)
    return WellResponse(tool, sent, text, is_error, answer)


def list_tools(base_url=DEFAULT_BASE_URL, timeout=DEFAULT_TIMEOUT, insecure=False,
               request_id=1):
    """tools/list: the real tool names and argument schemas, from the well."""
    payload = build_request("tools/list", {}, request_id)
    body = post(base_url, payload, timeout=timeout, insecure=insecure)
    result = unwrap(parse_body(body))
    tools = result.get("tools")
    if not isinstance(tools, list):
        raise NetworkError("the well answered tools/list without a tools list")
    return tools


def count_hits(text):
    """How many search hit lines a reply carries (a hit line starts with '[')."""
    return sum(1 for line in (text or "").splitlines() if line.startswith("["))


def limit_hits(text, limit):
    """Trim search hits locally; the tool has no limit argument.

    Returns (text, kept, dropped). Header and footer lines of the reply are
    kept as they are, only hit lines are cut.
    """
    if limit is None:
        return text, count_hits(text), 0
    kept = 0
    dropped = 0
    note_added = False
    out = []
    for line in (text or "").splitlines():
        if line.startswith("["):
            if kept < limit:
                out.append(line)
                kept += 1
            else:
                dropped += 1
                if not note_added:
                    out.append("(the rest is hidden by --limit)")
                    note_added = True
        else:
            out.append(line)
    return "\n".join(out), kept, dropped
