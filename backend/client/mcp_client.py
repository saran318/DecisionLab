"""M3 — MCP Client (Module 3).

Async stdio client for the DecisionLab MCP server, using the official MCP
Python SDK (``mcp`` 2.3.0). The client is intentionally generic: it knows
nothing about the specific tools beyond forwarding names and arguments, and
returns each tool's structured result dict as-is.

SDK pattern used (verified against mcp 2.3.0):
- ``mcp.client.stdio.stdio_client(StdioServerParameters(...))`` -> (read, write)
- ``mcp.client.session.ClientSession(read, write)`` -> ``await session.initialize()``
- ``await session.list_tools()`` -> ``ListToolsResult`` with ``tools[i].input_schema``
- ``await session.call_tool(name, arguments)`` -> ``CallToolResult`` with
  ``is_error`` and ``structured_content`` (snake_case fields in 2.3.0).
"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

REPO_ROOT = Path(__file__).resolve().parents[2]


class MCPClientError(Exception):
    """Base error for MCP client failures."""


class MCPConnectionError(MCPClientError):
    """Could not start/connect to the MCP server, or the connection dropped."""


class MCPTimeoutError(MCPClientError):
    """A tool call or connection attempt exceeded its timeout."""


class MCPToolError(MCPClientError):
    """Protocol-level tool error or unreadable tool result."""


def _is_connection_lost(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    return any(
        token in name
        for token in ("closed", "broken", "endofstream", "connection", "stream")
    ) or isinstance(exc, (OSError, EOFError))


def _extract_text(result: Any) -> str | None:
    """Join text content items from a CallToolResult."""
    chunks: list[str] = []
    for item in getattr(result, "content", None) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            chunks.append(text)
    if not chunks:
        return None
    return "\n".join(chunks)


class MCPClient:
    """Async stdio MCP client for the DecisionLab server."""

    def __init__(
        self,
        server_command: list[str] | None = None,
        *,
        env: dict[str, str] | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self._server_command = (
            list(server_command)
            if server_command
            else [sys.executable, "-m", "backend.server.mcp_server"]
        )
        self._env = dict(env) if env is not None else None
        self._timeout_s = float(timeout_s)
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None

    # -- lifecycle ---------------------------------------------------------

    def _params(self) -> StdioServerParameters:
        command = self._server_command[0]
        args = self._server_command[1:]
        return StdioServerParameters(
            command=command,
            args=args,
            env=self._env,
            cwd=str(REPO_ROOT),
        )

    async def connect(self) -> None:
        """Start the MCP server over stdio and initialize the session."""
        if self._session is not None:
            return
        stack = AsyncExitStack()
        try:
            read_stream, write_stream = await asyncio.wait_for(
                stack.enter_async_context(stdio_client(self._params())),
                timeout=self._timeout_s,
            )
            session = await asyncio.wait_for(
                stack.enter_async_context(ClientSession(read_stream, write_stream)),
                timeout=self._timeout_s,
            )
            await asyncio.wait_for(session.initialize(), timeout=self._timeout_s)
        except BaseException as exc:
            try:
                await stack.aclose()
            except Exception:
                pass
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise MCPConnectionError(
                f"could not start or initialize MCP server: {type(exc).__name__}: {exc}"
            ) from exc
        self._stack = stack
        self._session = session

    async def close(self) -> None:
        """Close the session and server process. Safe to call multiple times."""
        stack, self._stack = self._stack, None
        self._session = None
        if stack is None:
            return
        try:
            await stack.aclose()
        except BaseException as exc:  # pragma: no cover - shutdown noise
            if isinstance(exc, asyncio.CancelledError):
                raise
            # Closing must remain idempotent/best-effort.

    async def __aenter__(self) -> "MCPClient":
        await self.connect()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    # -- operations --------------------------------------------------------

    def _require_session(self) -> ClientSession:
        if self._session is None:
            raise MCPConnectionError("MCP client is not connected; call connect() first")
        return self._session

    async def list_tools(self) -> list[dict[str, Any]]:
        """Return neutral tool specs: name, description, parameters schema."""
        session = self._require_session()
        try:
            result = await asyncio.wait_for(
                session.list_tools(), timeout=self._timeout_s
            )
        except asyncio.TimeoutError as exc:
            raise MCPTimeoutError(
                f"list_tools timed out after {self._timeout_s}s"
            ) from exc
        except Exception as exc:
            if _is_connection_lost(exc):
                raise MCPConnectionError(
                    f"connection to MCP server lost: {type(exc).__name__}: {exc}"
                ) from exc
            raise MCPClientError(f"list_tools failed: {type(exc).__name__}: {exc}") from exc

        specs: list[dict[str, Any]] = []
        for tool in getattr(result, "tools", None) or []:
            schema = getattr(tool, "input_schema", None)
            if schema is None:
                schema = getattr(tool, "inputSchema", None)
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            specs.append(
                {
                    "name": str(tool.name),
                    "description": str(getattr(tool, "description", None) or ""),
                    "parameters": dict(schema),
                }
            )
        return specs

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call an MCP tool and return its structured dict result as-is."""
        session = self._require_session()
        try:
            result = await asyncio.wait_for(
                session.call_tool(name, arguments), timeout=self._timeout_s
            )
        except asyncio.TimeoutError as exc:
            raise MCPTimeoutError(
                f"tool call {name!r} timed out after {self._timeout_s}s"
            ) from exc
        except MCPError as exc:
            raise MCPToolError(f"tool call {name!r} failed: {exc}") from exc
        except Exception as exc:
            if _is_connection_lost(exc):
                raise MCPConnectionError(
                    f"connection to MCP server lost: {type(exc).__name__}: {exc}"
                ) from exc
            raise MCPToolError(
                f"tool call {name!r} failed: {type(exc).__name__}: {exc}"
            ) from exc

        # Some SDK variants can return a wrapper with `.root`.
        root = getattr(result, "root", result)

        if getattr(root, "is_error", False) or getattr(root, "isError", False):
            detail = _extract_text(root) or f"tool {name!r} returned a protocol error"
            raise MCPToolError(detail)

        structured = getattr(root, "structured_content", None)
        if structured is None:
            structured = getattr(root, "structuredContent", None)
        if isinstance(structured, dict):
            return structured

        text = _extract_text(root)
        if text is not None:
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError) as exc:
                raise MCPToolError(
                    f"tool {name!r} returned non-JSON text content"
                ) from exc
            if isinstance(parsed, dict):
                return parsed
            raise MCPToolError(
                f"tool {name!r} returned JSON that is not an object"
            )
        raise MCPToolError(f"tool {name!r} returned an unreadable result")
