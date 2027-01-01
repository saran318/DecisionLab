"""M3 tests for the MCP client.

Integration tests run against the real DecisionLab MCP server over stdio
(offline, no network): ``python -m backend.server.mcp_server``.
"""

from __future__ import annotations

import asyncio

import pytest

from backend.client.mcp_client import (
    MCPClient,
    MCPClientError,
    MCPConnectionError,
    MCPTimeoutError,
    MCPToolError,
)

HAND_ARGS = {
    "options": ["A", "B"],
    "criteria": [
        {"name": "price", "direction": "lower_is_better"},
        {"name": "speed", "direction": "higher_is_better"},
    ],
    "values": {
        "A": {"price": 10, "speed": 5},
        "B": {"price": 20, "speed": 10},
    },
    "weights": {"price": 5, "speed": 5},
}


def test_exception_hierarchy():
    assert issubclass(MCPConnectionError, MCPClientError)
    assert issubclass(MCPTimeoutError, MCPClientError)
    assert issubclass(MCPToolError, MCPClientError)


def test_list_tools_returns_three_neutral_specs():
    async def run():
        async with MCPClient() as client:
            return await client.list_tools()

    specs = asyncio.run(run())
    assert [s["name"] for s in specs] == [
        "check_inputs",
        "score_options",
        "find_flip_points",
    ]
    for spec in specs:
        assert spec["description"]
        assert isinstance(spec["parameters"], dict)
        assert spec["parameters"].get("type") == "object"
        assert "properties" in spec["parameters"]


def test_check_inputs_valid_and_invalid():
    async def run():
        async with MCPClient() as client:
            valid = await client.call_tool(
                "check_inputs",
                {
                    "options": ["A"],
                    "criteria": [{"name": "price", "direction": "lower_is_better"}],
                    "values": {"A": {"price": 10}},
                },
            )
            invalid = await client.call_tool(
                "check_inputs",
                {
                    "options": ["A"],
                    "criteria": [{"name": "price", "direction": "lower_is_better"}],
                    "values": {"A": {"price": 0}},
                },
            )
            return valid, invalid

    valid, invalid = asyncio.run(run())
    assert valid == {"ok": True, "ready": True, "problems": []}
    assert invalid["ok"] is True
    assert invalid["ready"] is False
    assert len(invalid["problems"]) >= 1
    assert "price" in invalid["problems"][0]


def test_score_options_hand_example_returns_both_totals_and_tie():
    async def run():
        async with MCPClient() as client:
            return await client.call_tool("score_options", HAND_ARGS)

    result = asyncio.run(run())
    assert result["ok"] is True
    ranking = {row["option"]: row for row in result["ranking"]}
    assert ranking["A"]["total"] == 75.0
    assert ranking["B"]["total"] == 75.0
    assert ranking["A"]["rank"] == 1
    assert ranking["B"]["rank"] == 1
    assert result["ties"] == [["A", "B"]]


def test_score_options_validation_error_is_returned_as_structured_dict():
    async def run():
        bad = dict(HAND_ARGS)
        bad["weights"] = {"price": 5, "speed": 15}
        async with MCPClient() as client:
            return await client.call_tool("score_options", bad)

    result = asyncio.run(run())
    assert result["ok"] is False
    assert result["error"]["code"] == "validation_error"


def test_find_flip_points_returns_structured_list():
    async def run():
        async with MCPClient() as client:
            return await client.call_tool("find_flip_points", HAND_ARGS)

    result = asyncio.run(run())
    assert result["ok"] is True
    assert isinstance(result["flip_points"], list)
    assert [fp["criterion"] for fp in result["flip_points"]] == ["price", "speed"]


def test_bad_server_command_raises_connection_error():
    async def run():
        async with MCPClient(["definitely-not-a-real-executable-xyz"]):
            pass

    with pytest.raises(MCPConnectionError):
        asyncio.run(run())


def test_unknown_tool_raises_tool_error():
    async def run():
        async with MCPClient() as client:
            await client.call_tool("not_a_real_tool", {})

    with pytest.raises(MCPToolError):
        asyncio.run(run())


def test_close_is_idempotent_and_operations_after_close_raise_connection_error():
    async def run():
        client = MCPClient()
        await client.connect()
        await client.close()
        await client.close()
        with pytest.raises(MCPConnectionError):
            await client.list_tools()
        with pytest.raises(MCPConnectionError):
            await client.call_tool("check_inputs", {})

    asyncio.run(run())


def test_client_not_connected_raises_connection_error():
    async def run():
        client = MCPClient()
        with pytest.raises(MCPConnectionError):
            await client.list_tools()
        with pytest.raises(MCPConnectionError):
            await client.call_tool("check_inputs", {})

    asyncio.run(run())
