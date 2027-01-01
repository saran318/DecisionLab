"""M9 — Command-line interface (Module 9).

Interactive chat loop for DecisionLab::

    python -m backend.cli

The CLI displays replies produced by the harness, asks the user to approve or
edit proposed weights when scoring is blocked pending approval, and keeps the
session alive across recoverable model/MCP errors. It never computes scores
itself; all scoring happens behind the MCP server (Module 1).
"""

from __future__ import annotations

import asyncio
import inspect
import math
import re
from typing import Any, Callable

from backend.client.mcp_client import (
    MCPClient,
    MCPConnectionError,
    MCPTimeoutError,
)
from backend.harness.agent import AgentHarness
from backend.harness.model_adapter import (
    ModelAdapterError,
    ModelConfigError,
    create_adapter,
)
from backend.storage.logs import EventLogger

BANNER = "DecisionLab — describe a decision. Type /exit to quit."
APPROVAL_PROMPT = "Approve these weights? [y]es / edit as name=value, ... / [n]o> "
GOODBYE = "Goodbye."
MAX_APPROVAL_PROMPTS = 3
EXIT_COMMANDS = {"/exit", "/quit"}


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _safe_close(client: Any) -> None:
    try:
        result = client.close()
        if inspect.isawaitable(result):
            await result
    except Exception:
        pass


def _friendly_error(exc: BaseException) -> str:
    """Short, secret-free error text for the user."""
    text = str(exc).strip() or type(exc).__name__
    # Keep single-line and reasonably short so stray details never flood the terminal.
    text = text.splitlines()[0]
    return text[:300]


def parse_weight_edits(text: str, criteria: list[str]) -> dict[str, float] | None:
    """Parse ``name=value`` edits (comma/space separated) for the current criteria.

    Returns ``None`` unless the names exactly match ``criteria`` and every value
    is a finite number. Range validation (0-10, at least one positive) is done
    by the RuleEngine via ``harness.record_approval``.
    """
    tokens = [tok for tok in re.split(r"[,\s]+", text.strip()) if tok]
    if not tokens:
        return None
    edits: dict[str, float] = {}
    for token in tokens:
        if "=" not in token:
            return None
        name, raw_value = token.split("=", 1)
        name = name.strip()
        raw_value = raw_value.strip()
        if not name or not raw_value:
            return None
        try:
            value = float(raw_value)
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        if name in edits:
            return None
        edits[name] = value
    if set(edits) != set(criteria):
        return None
    return edits


def _parse_approval_answer(
    answer: str, criteria: list[str]
) -> tuple[str, dict[str, float] | None]:
    """Classify user input at the approval prompt.

    Returns one of: ("approve", None), ("decline", None), ("edit", weights),
    ("invalid", None).
    """
    stripped = answer.strip()
    lowered = stripped.lower()
    if lowered in ("y", "yes"):
        return "approve", None
    if lowered in ("", "n", "no"):
        return "decline", None
    edits = parse_weight_edits(stripped, criteria)
    if edits is not None:
        return "edit", edits
    return "invalid", None


async def _dispatch(
    harness: AgentHarness,
    text: str,
    print_fn: Callable[..., None],
) -> tuple[Any | None, bool]:
    """Call the harness, converting expected errors to friendly messages.

    Returns ``(result, keep_going)``. When an error is handled, ``result`` is
    None and ``keep_going`` is True for recoverable errors.
    """
    try:
        result = await harness.handle_user_message(text)
        return result, True
    except (MCPConnectionError, MCPTimeoutError, ModelAdapterError) as exc:
        print_fn(f"Error: {_friendly_error(exc)}")
        return None, True
    except KeyboardInterrupt:
        raise
    except Exception as exc:  # unexpected bug or malformed response
        print_fn(f"Something went wrong ({type(exc).__name__}): {_friendly_error(exc)}")
        return None, True


async def run_cli(
    *,
    adapter: Any | None = None,
    mcp_client: Any | None = None,
    logger: Any | None = None,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[..., None] = print,
) -> int:
    """Run the interactive DecisionLab CLI loop. Returns a process exit code."""
    if adapter is None:
        try:
            adapter = create_adapter()
        except ModelConfigError as exc:
            print_fn(f"DecisionLab could not start: {_friendly_error(exc)}")
            print_fn(
                "Set GEMINI_API_KEY in your environment or .env file, then try again."
            )
            return 1

    owns_client = False
    client = mcp_client
    if client is None:
        client = MCPClient()
        owns_client = True
        try:
            await _maybe_await(client.connect())
        except MCPConnectionError as exc:
            print_fn(
                "DecisionLab could not start the decision tools service: "
                f"{_friendly_error(exc)}"
            )
            await _safe_close(client)
            return 1
        except Exception as exc:
            print_fn(f"DecisionLab could not start: {_friendly_error(exc)}")
            await _safe_close(client)
            return 1

    try:
        if logger is None:
            logger = EventLogger()
        harness = AgentHarness(adapter, client, logger=logger)
        print_fn(BANNER)

        while True:
            try:
                raw_text = input_fn("You> ")
            except (EOFError, KeyboardInterrupt):
                print_fn(GOODBYE)
                return 0
            text = "" if raw_text is None else str(raw_text)
            stripped = text.strip()
            if not stripped:
                continue
            if stripped.lower() in EXIT_COMMANDS:
                print_fn(GOODBYE)
                return 0

            result, _ = await _dispatch(harness, stripped, print_fn)
            if result is None:
                continue
            print_fn(result.reply)

            awaiting = bool(result.awaiting_approval)
            proposed = result.proposed_weights
            prompts_this_turn = 0

            while awaiting and proposed and prompts_this_turn < MAX_APPROVAL_PROMPTS:
                prompts_this_turn += 1
                criteria = list(proposed.keys())
                print_fn("Proposed weights (0-10):")
                for name, weight in proposed.items():
                    print_fn(f"  {name}: {weight}")

                try:
                    answer = input_fn(APPROVAL_PROMPT)
                except (EOFError, KeyboardInterrupt):
                    print_fn(GOODBYE)
                    return 0
                answer_text = "" if answer is None else str(answer)
                action, edits = _parse_approval_answer(answer_text, criteria)

                if action == "decline":
                    print_fn("Scoring stays blocked until you approve the weights.")
                    break

                if action == "invalid":
                    if prompts_this_turn < MAX_APPROVAL_PROMPTS:
                        print_fn(
                            "I couldn't read that. Enter 'y', 'n', or weight edits "
                            "like 'price=7, speed=3' using exactly these criteria: "
                            + ", ".join(criteria)
                        )
                        continue
                    print_fn(
                        "Too many unrecognised entries. Scoring stays blocked; "
                        "please send your decision again."
                    )
                    break

                if action == "approve":
                    chosen = dict(proposed)
                    approval_message = "I approve these weights. Please continue."
                else:
                    assert edits is not None
                    chosen = edits
                    weights_text = ", ".join(f"{k}={v}" for k, v in chosen.items())
                    approval_message = (
                        f"I approve these weights: {weights_text}. Please continue."
                    )

                try:
                    harness.record_approval(chosen)
                except Exception as exc:
                    print_fn(
                        f"Those weights could not be approved: {_friendly_error(exc)}"
                    )
                    break

                result, _ = await _dispatch(harness, approval_message, print_fn)
                if result is None:
                    break
                print_fn(result.reply)
                awaiting = bool(result.awaiting_approval)
                proposed = result.proposed_weights

            if awaiting and prompts_this_turn >= MAX_APPROVAL_PROMPTS:
                print_fn(
                    "Scoring is still waiting for approval. Please send a new message "
                    "when you are ready."
                )
    finally:
        if owns_client:
            await _safe_close(client)


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``python -m backend.cli``."""
    return asyncio.run(run_cli())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
