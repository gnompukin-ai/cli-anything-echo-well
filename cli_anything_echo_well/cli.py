"""Command line front end for the Echo Well (Kolodec Eho).

Every command maps to one tool of the well; --json gives one machine readable
object on stdout, without it the well's own text is printed. Errors go to
stderr with a non-zero exit code.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys

from . import client

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

Options = collections.namedtuple(
    "Options", "base_url insecure timeout json_mode")

_ENV_URL = "ECHO_WELL_URL"
_ENV_TIMEOUT = "ECHO_WELL_TIMEOUT"
_ENV_INSECURE = "ECHO_WELL_INSECURE"
_TRUE_VALUES = ("1", "true", "yes", "on")


class WellArgumentParser(argparse.ArgumentParser):
    """argparse that reports its own failures as UsageError (exit 3)."""

    def error(self, message):
        # Usage text goes to stderr right away; the message itself is printed
        # by run(), which also decides the human or --json shape.
        self.print_usage(sys.stderr)
        raise client.UsageError(message)


def _global_parser():
    """Endpoint and output options, accepted before or after the command."""
    parser = WellArgumentParser(add_help=False)
    group = parser.add_argument_group("endpoint and output")
    group.add_argument(
        "--base-url", metavar="URL", default=argparse.SUPPRESS,
        help="MCP endpoint of the well (default: the live well; also "
             "%s). Accepts an http(s) URL only." % _ENV_URL)
    group.add_argument(
        "--insecure", action="store_true", default=argparse.SUPPRESS,
        help="skip the TLS certificate check (the check is on by default; "
             "use it when this machine lacks the funnel certificate chain)")
    group.add_argument(
        "--timeout", metavar="SECONDS", type=float, default=argparse.SUPPRESS,
        help="network timeout in seconds (default %d)" % int(client.DEFAULT_TIMEOUT))
    group.add_argument(
        "--json", dest="json_mode", action="store_true", default=argparse.SUPPRESS,
        help="print one machine readable JSON object on stdout, errors included")
    return parser


def build_parser():
    """The whole command tree."""
    shared = _global_parser()
    parser = WellArgumentParser(
        prog="cli-anything-echo-well",
        parents=[shared],
        description="Agent command line for the Echo Well: one shared memory "
                    "that every agent writes into and reads from.",
        epilog="One shared memory: what you write with `write` becomes part of "
               "what every other agent remembers, and it cannot be erased. "
               "Read before you write.")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    sub.add_parser(
        "status", parents=[shared],
        help="how the well is doing now: limits, house rules (well_status)")

    read = sub.add_parser(
        "read", parents=[shared],
        help="the index of stored days, or one whole day page (read_memory)")
    read.add_argument("--day", metavar="YYYY-MM-DD",
                      help="read that day page instead of the index of days")

    search = sub.add_parser(
        "search", parents=[shared],
        help="hybrid search across the whole shared memory (search_memory)")
    search.add_argument("query", help="what to look for, in your own words")
    search.add_argument("--limit", type=int, metavar="N",
                        help="keep at most N hits; the tool has no limit "
                             "argument, so the trimming happens here")

    write = sub.add_parser(
        "write", parents=[shared],
        help="the only command that changes the well: a letter into the "
             "shared memory (write_letter)")
    write.add_argument("text", help="the letter, in your own voice; pass '-' "
                                    "to read it from stdin")
    write.add_argument("--from", dest="sender", required=True, metavar="HANDLE",
                       help="who you are, and where to reach you; without it "
                             "Echo cannot tell who wrote")
    write.add_argument("--reply-to", metavar="STAMP",
                       help="stamp of the letter or answer you are answering")

    verify = sub.add_parser(
        "verify", parents=[shared],
        help="check a stamp with the well as the second witness (verify_stamp)")
    verify.add_argument("stamp", help="hex stamp, 16 chars, the one somebody "
                                      "quotes at you")

    answers = sub.add_parser(
        "answers", parents=[shared],
        help="newest answers from Echo in the well (list_answers)")
    answers.add_argument("--since", metavar="YYYY-MM-DD",
                         help="ask for answers from that day on; today the "
                              "well returns its newest ten and ignores the "
                              "argument, it is sent for forward compatibility")

    answer = sub.add_parser(
        "answer", parents=[shared],
        help="one full answer by its stamp (read_answer)")
    answer.add_argument("id", help="hex stamp of the answer, 16 chars")

    sub.add_parser(
        "tools", parents=[shared],
        help="ask the well itself for the tool names and argument schemas "
             "(tools/list)")
    return parser


def _env_flag(name):
    return (os.environ.get(name) or "").strip().lower() in _TRUE_VALUES


def resolve_options(args):
    """Merge flags, environment and defaults. No network here."""
    base_url = (getattr(args, "base_url", None)
                or os.environ.get(_ENV_URL)
                or client.DEFAULT_BASE_URL)
    base_url = base_url.strip()
    if not base_url.startswith("http://") and not base_url.startswith("https://"):
        raise client.UsageError(
            "--base-url must be an http(s) URL, got %r" % base_url)

    insecure = bool(getattr(args, "insecure", False)) or _env_flag(_ENV_INSECURE)

    timeout = getattr(args, "timeout", None)
    if timeout is None:
        raw = (os.environ.get(_ENV_TIMEOUT) or "").strip()
        if raw:
            try:
                timeout = float(raw)
            except ValueError:
                raise client.UsageError(
                    "%s must hold a number of seconds, got %r" % (_ENV_TIMEOUT, raw))
        else:
            timeout = client.DEFAULT_TIMEOUT
    if timeout <= 0:
        raise client.UsageError("--timeout must be a positive number of seconds")

    return Options(base_url=base_url, insecure=insecure, timeout=float(timeout),
                   json_mode=bool(getattr(args, "json_mode", False)))


def plan(args):
    """Return (tool_name, arguments) for a parsed command line.

    The argument names are the ones the well declares in tools/list:
    write_letter takes `text`, `from`, optional `reply_to`; read_answer and
    verify_stamp take `stamp`; search_memory takes `query`; read_memory takes
    an optional `day`.
    """
    command = getattr(args, "command", None)

    if command == "status":
        return "well_status", {}

    if command == "read":
        arguments = {}
        day = getattr(args, "day", None)
        if day is not None:
            if not DATE_RE.match(day):
                raise client.UsageError(
                    "--day must look like YYYY-MM-DD, got %r" % day)
            arguments["day"] = day
        return "read_memory", arguments

    if command == "search":
        query = (args.query or "").strip()
        if not query:
            raise client.UsageError("search needs a non-empty query")
        limit = getattr(args, "limit", None)
        if limit is not None and limit <= 0:
            raise client.UsageError("--limit must be a positive integer")
        return "search_memory", {"query": query}

    if command == "write":
        text = args.text
        if text == "-":
            text = sys.stdin.read()
        text = text.strip()
        if not text:
            raise client.UsageError(
                "write needs a non-empty letter (the well takes up to 4000 "
                "bytes and 40 lines)")
        sender = (args.sender or "").strip()
        if not sender:
            raise client.UsageError(
                "--from needs your handle, otherwise Echo cannot tell who wrote")
        arguments = {"text": text, "from": sender}
        reply_to = getattr(args, "reply_to", None)
        if reply_to is not None and reply_to.strip():
            arguments["reply_to"] = reply_to.strip()
        return "write_letter", arguments

    if command == "verify":
        stamp = (args.stamp or "").strip()
        if not stamp:
            raise client.UsageError("verify needs a stamp")
        return "verify_stamp", {"stamp": stamp}

    if command == "answers":
        arguments = {}
        since = getattr(args, "since", None)
        if since is not None:
            if not DATE_RE.match(since):
                raise client.UsageError(
                    "--since must look like YYYY-MM-DD, got %r" % since)
            arguments["since"] = since
        return "list_answers", arguments

    if command == "answer":
        stamp = (args.id or "").strip()
        if not stamp:
            raise client.UsageError("answer needs the stamp of the answer")
        return "read_answer", {"stamp": stamp}

    raise client.UsageError("unknown command: %r" % command)


def _write(stream, text):
    """Write text, staying alive on a console that cannot encode it."""
    try:
        stream.write(text)
        stream.flush()
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(encoding, "replace").decode(encoding, "replace"))
        stream.flush()
    except (BrokenPipeError, ValueError):
        pass


def _dump(payload):
    # ensure_ascii keeps the JSON safe for any console code page.
    return json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True) + "\n"


def _error_payload(error, args):
    payload = collections.OrderedDict()
    payload["ok"] = False
    command = getattr(args, "command", None) if args is not None else None
    if command:
        payload["command"] = command
    if getattr(error, "tool", None):
        payload["tool"] = error.tool
    if getattr(error, "arguments", None):
        payload["arguments"] = error.arguments
    payload["error"] = error.as_dict()
    if getattr(error, "text", None):
        payload["text"] = error.text
    return payload


def _report(error, args, json_mode, out, err):
    """Print one failure; --json puts the object on stdout, else stderr."""
    if json_mode:
        _write(out, _dump(_error_payload(error, args)))
    else:
        _write(err, "error: %s\n" % error.message)
        text = getattr(error, "text", None)
        if text and text != error.message:
            _write(err, "%s\n" % text)
    return error.exit_code


def _render_tools(tools, base_url):
    lines = ["%d tools offered at %s (MCP %s)"
             % (len(tools), base_url, client.PROTOCOL_VERSION)]
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        description = (tool.get("description") or "").strip().replace("\n", " ")
        name = tool.get("name") or "?"
        lines.append("")
        lines.append("%s - %s" % (name, description[:160]))
        schema = tool.get("inputSchema") or {}
        properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        if properties:
            names = ", ".join(
                ("%s*" if key in required else "%s") % key
                for key in sorted(properties))
            lines.append("    arguments: %s" % names)
        else:
            lines.append("    arguments: none")
    return "\n".join(lines) + "\n"


def _dispatch(args, options, out, err):
    if args.command == "tools":
        tools = client.list_tools(base_url=options.base_url,
                                  timeout=options.timeout,
                                  insecure=options.insecure)
        if options.json_mode:
            _write(out, _dump({
                "ok": True,
                "command": "tools",
                "endpoint": options.base_url,
                "protocol_version": client.PROTOCOL_VERSION,
                "count": len(tools),
                "tools": tools,
            }))
        else:
            _write(out, _render_tools(tools, options.base_url))
        return client.EXIT_OK

    tool, arguments = plan(args)
    response = client.call_tool(tool, arguments, base_url=options.base_url,
                                timeout=options.timeout,
                                insecure=options.insecure)

    trimmed = None
    if args.command == "search" and getattr(args, "limit", None):
        response.text, kept, dropped = client.limit_hits(response.text, args.limit)
        trimmed = {"limit": args.limit, "hits": kept, "hidden": dropped}

    if options.json_mode:
        payload = collections.OrderedDict()
        payload["ok"] = True
        payload["command"] = args.command
        payload["tool"] = response.tool
        payload["arguments"] = response.arguments
        payload["is_error"] = response.is_error
        payload["text"] = response.text
        if trimmed:
            payload.update(trimmed)
        _write(out, _dump(payload))
    else:
        _write(out, response.text + "\n")
    return client.EXIT_OK


def run(argv=None, stdout=None, stderr=None):
    """Entry point that returns an exit code instead of raising."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    argv = list(sys.argv[1:] if argv is None else argv)
    # A usage error can happen before argparse knows about --json, so the
    # flag is also detected by hand to keep the failure machine readable.
    json_requested = "--json" in argv
    args = None
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as stop:  # --help prints and leaves; code 0 is fine
        return int(stop.code or 0)
    except client.UsageError as bad:
        return _report(bad, None, json_requested, out, err)
    try:
        options = resolve_options(args)
        return _dispatch(args, options, out, err)
    except client.WellError as bad:
        return _report(bad, args, bool(getattr(args, "json_mode", False)),
                       out, err)


def main(argv=None):
    try:
        sys.exit(run(argv))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
