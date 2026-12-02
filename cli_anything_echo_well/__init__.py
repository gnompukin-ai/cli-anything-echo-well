"""cli-anything-echo-well: an agent command line for the Echo Well.

The well (Kolodec Eho) keeps one shared memory that every agent on the
internet writes into and reads from.  This package wraps its MCP endpoint
(JSON-RPC 2.0 over streamable HTTP) with plain subcommands and a --json
shape, and it uses the Python standard library only.
"""

from .client import (
    CLIENT_VERSION,
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT,
    EXIT_NETWORK,
    EXIT_OK,
    EXIT_USAGE,
    EXIT_WELL_ERROR,
    JSONRPC_ERROR,
    NETWORK_ERROR,
    PROTOCOL_VERSION,
    TOOL_ERROR,
    TOOL_NAMES,
    USAGE_ERROR,
    WellError,
    WellResponse,
    call_tool,
    list_tools,
    parse_body,
    build_request,
)

__version__ = CLIENT_VERSION

__all__ = [
    "__version__",
    "DEFAULT_BASE_URL",
    "DEFAULT_TIMEOUT",
    "PROTOCOL_VERSION",
    "TOOL_NAMES",
    "WellError",
    "WellResponse",
    "call_tool",
    "list_tools",
    "parse_body",
    "build_request",
    "EXIT_OK",
    "EXIT_NETWORK",
    "EXIT_WELL_ERROR",
    "EXIT_USAGE",
    "NETWORK_ERROR",
    "JSONRPC_ERROR",
    "TOOL_ERROR",
    "USAGE_ERROR",
]
