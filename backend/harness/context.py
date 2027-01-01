"""M5 — Agent Harness & Context (Pi).

Structured conversation context and decision state, matching WAVE2_INTERFACE.md §3.1.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Literal

from backend.harness.model_adapter import ChatMessage, ToolCall

ApprovalStatus = Literal["none", "proposed", "approved", "stale"]


@dataclass
class DecisionState:
    """State of the current decision under discussion."""

    options: list[str] = field(default_factory=list)
    """Option names; distinct, non-empty strings."""

    criteria: list[dict[str, str]] = field(default_factory=list)
    """Criterion spec: [{name, direction}, ...]; direction is
    ``"higher_is_better"`` or ``"lower_is_better"``."""

    values: dict[str, dict[str, float]] = field(default_factory=dict)
    """option → {criterion → value}; keys must match ``criteria`` names."""

    proposed_weights: dict[str, float] | None = None
    """Weights proposed but not yet approved (set by ``RuleEngine``)."""

    approved_weights: dict[str, float] | None = None
    """Weights that have been explicitly approved by the user."""

    approval_status: ApprovalStatus = "none"
    """Current approval state: none / proposed / approved / stale."""

    stage: str = "collecting"
    """Workflow stage: collecting | awaiting_approval | approved | scored."""

    last_score_result: dict[str, Any] | None = None
    """Result from the most recent successful ``score_options`` call."""

    last_flip_result: dict[str, Any] | None = None
    """Result from the most recent successful ``find_flip_points`` call."""


@dataclass
class ConversationContext:
    """Conversation context with trimming for model input."""

    messages: list[ChatMessage] = field(default_factory=list)
    """All messages including system messages; never trimmed from the left.

    The internal list may grow up to ``max_messages`` non-system messages plus
    all system messages.  The ``build_messages()`` method returns a *copy*
    suitable for the model, applying the trimming rule described below.
    """

    decision: DecisionState = field(default_factory=DecisionState)
    """Decision state; per-instance defaults via ``field(default_factory=...)``."""

    max_messages: int = 40
    """Maximum non‑system messages kept when building the model window."""

    # -----------------------------------------------------------------
    # Adding messages
    # -----------------------------------------------------------------

    def add_system(self, text: str) -> None:
        """Append a system‑role message."""
        self.messages.append(ChatMessage(role="system", content=text))

    def add_user(self, text: str) -> None:
        """Append a user‑role message."""
        self.messages.append(ChatMessage(role="user", content=text))

    def add_assistant(
        self, text: str | None = None, tool_calls: list[ToolCall] | None = None
    ) -> None:
        """Append an assistant‑role message with optional text and tool calls."""
        calls = tool_calls or []
        self.messages.append(ChatMessage(role="assistant", content=text, tool_calls=calls))

    def add_tool_result(self, tool_call_id: str, name: str, content: str) -> None:
        """Append a tool‑result message."""
        self.messages.append(
            ChatMessage(role="tool", content=content, tool_call_id=tool_call_id, name=name)
        )

    # -----------------------------------------------------------------
    # Building the model window
    # -----------------------------------------------------------------

    def build_messages(self) -> list[ChatMessage]:
        """Return a copy of messages ready for the model.

        Trimming rule (WAVE2 §3.1):

        1. Keep **all** system messages (moved to the front, order preserved).
        2. From the non‑system messages, keep the **most recent**
           ``max_messages`` messages.
        3. Drop any ``tool`` message whose preceding assistant message
           (the one with the matching ``tool_call_id``, or the immediately
           preceding assistant message if no id is present) is **not** among
           the kept non‑system messages.  In other words, an orphan tool
           message (its assistant was dropped) is removed.
        4. The structured ``decision`` is **never** affected by trimming.

        The returned list consists of:
          [system messages (in original order)] + [kept non-system messages
          (in original order)].

        All returned ChatMessage objects are *copies* (via
        ``dataclasses.replace``) so that callers cannot mutate the context
        state by modifying the returned list items.
        """
        # -----------------------------------------------------------------
        # Step 1: separate system and non-system messages
        # -----------------------------------------------------------------
        system_msgs: list[ChatMessage] = []
        non_system: list[ChatMessage] = []

        for msg in self.messages:
            if msg.role == "system":
                system_msgs.append(msg)
            else:
                non_system.append(msg)

        # -----------------------------------------------------------------
        # Step 2: keep the most recent max_messages non-system messages
        # -----------------------------------------------------------------
        kept_non_system = non_system[-self.max_messages :] if len(non_system) > self.max_messages else list(non_system)

        # -----------------------------------------------------------------
        # Step 3: drop orphan tool messages.
        # We first build a set of assistant messages that are in the kept window,
        # mapping any tool call id to its assistant message index, so we can
        # decide whether a tool message has its assistant still present.
        # -----------------------------------------------------------------
        # Build a set of assistant message ids (the msg.id is not available,
        # but we can map by position: an assistant message at position j in
        # kept_non_system is the "parent" of any tool message that appears
        # after it until the next assistant message.
        assistant_ids: set[int] = set()
        # Scan kept_non_system forward, tracking the last assistant index.
        last_assistant_pos: int | None = None
        for pos, msg in enumerate(kept_non_system):
            if msg.role == "assistant":
                last_assistant_pos = pos
                assistant_ids.add(id(msg))  # use object id as a stable marker
            elif msg.role == "tool" and last_assistant_pos is not None:
                # This tool message has a visible assistant in the kept window,
                # so we keep it.  We still need to check if the assistant's
                # tool_call_id matches this tool's id, but since we cannot
                # guarantee unique ids across runs, we use the positional rule:
                #   if there *is* a preceding assistant in the kept window,
                #   the tool message is NOT orphan.
                pass  # keep it

        # Now remove any tool message that does NOT have a preceding assistant
        # in the kept window.  We scan kept_non_system and remove tool messages
        # whose previous non-tool message (going backwards) is NOT an assistant
        # in the kept window.
        filtered: list[ChatMessage] = []
        for msg in kept_non_system:
            if msg.role == "tool":
                # Look backwards for the nearest preceding assistant in kept_non_system
                prev_assistant = None
                for prev in reversed(filtered):
                    if prev.role == "assistant":
                        prev_assistant = prev
                        break
                # If there is no preceding assistant in the kept window,
                # this is an orphan tool message → drop it.
                if prev_assistant is None:
                    continue  # drop
                # Even if there is a preceding assistant, we should ideally check
                # the tool_call_id, but the contract says "no orphan tool messages"
                # meaning a tool message whose assistant was dropped.  Since we
                # only drop tools whose assistant was *not* in the kept window,
                # we keep it here.
            filtered.append(msg)
        kept_non_system = filtered

        # -----------------------------------------------------------------
        # Step 4: assemble result (copies of messages)
        # -----------------------------------------------------------------
        # Return copies so callers can't mutate context state.
        result: list[ChatMessage] = []
        for msg in system_msgs + kept_non_system:
            # dataclasses.replace creates a shallow copy; we keep the same fields
            copy = dataclasses.replace(msg)
            result.append(copy)

        return result