"""Bounded extraction of conversation text without reading tool results."""

import hashlib
import re
from collections.abc import Iterable
from typing import Any

from .identity import speaker_label

MEMORY_PREFIX = "<hindsight_memory>"
OMITTED = "\n[Long content omitted]\n"
FENCE = re.compile(r"(?ms)^\s*(`{3,}|~{3,})[^\n]*\n.*?(?:^\s*\1\s*$|\Z)")


def unwrap_prompt(text: str, template: str) -> str:
    """Remove only an exact application of AstrBot's configured prompt template.

    Args:
        text: Prepared user prompt, retained unchanged if it cannot be verified.
        template: This session's configured provider prompt prefix/template.

    Returns:
        The original input if reapplying the template exactly reproduces text.
        User-authored markup and unknown plugin wrappers are left intact.
    """
    if not template:
        return text
    parts = template.split("{{prompt}}")
    if len(parts) == 1:
        return text.removeprefix(template)
    size, remainder = divmod(len(text) - sum(map(len, parts)), len(parts) - 1)
    if size < 0 or remainder:
        return text
    original = text[len(parts[0]) : len(parts[0]) + size]
    return original if template.replace("{{prompt}}", original) == text else text


def is_identity_reminder(text: str) -> bool:
    """Detect AstrBot's per-turn identity/time boilerplate reminder."""
    if not (
        text.startswith("<system_reminder>") and text.endswith("</system_reminder>")
    ):
        return False
    lines = text[len("<system_reminder>") : -len("</system_reminder>")].splitlines()
    return bool(lines) and all(
        line.startswith(("User ID: ", "Group name: ", "Current datetime: "))
        for line in lines
    )


def text_parts(content: Any) -> list[str]:
    """Extract ordinary text parts, excluding temporary and recalled material.

    Args:
        content: An AstrBot message content string or list of content parts.

    Returns:
        Eligible original text blocks, without binary data or reasoning.
    """
    if isinstance(content, str):
        return [content] if not content.startswith(MEMORY_PREFIX) else []
    parts = []
    for part in content or []:
        if isinstance(part, dict):
            kind, text = part.get("type"), part.get("text", "")
            temporary = part.get("_no_save", False)
        else:
            kind, text = getattr(part, "type", None), getattr(part, "text", "")
            temporary = getattr(part, "_no_save", False)
        if (
            kind == "text"
            and isinstance(text, str)
            and not temporary
            and not text.startswith(MEMORY_PREFIX)
        ):
            parts.append(text)
    return parts


def compact_text(text: str, limit: int) -> str:
    """Bound text while folding large fenced code and oversized lines.

    Args:
        text: Original model-visible text.
        limit: Maximum output characters, including omission markers.

    Returns:
        Deterministic text with explicit markers wherever content was omitted.
    """
    text = FENCE.sub(
        lambda match: "[Code block omitted]" if len(match[0]) > 400 else match[0],
        text,
    )
    text = "\n".join(
        line if len(line) <= 600 else line[:160] + " [Long line omitted]"
        for line in text.splitlines()
    ).strip()
    if len(text) <= limit:
        return text
    remaining = max(0, limit - len(OMITTED))
    head = remaining * 2 // 3
    tail = remaining - head
    return (text[:head] + OMITTED + (text[-tail:] if tail else ""))[:limit]


def collect_material(
    candidates: list[tuple[str, str]],
    messages: Iterable[Any],
    final_text: str,
    turn_id: str,
    limit: int = 6000,
    *,
    prompt_template: str = "",
    source_metadata: dict[str, str] | None = None,
) -> tuple[list[tuple[str, str]], int]:
    """Keep prepared input only if it survived into the completed run context.

    Args:
        candidates: Input kind and original text captured before recall injection.
        messages: Final messages maintained by AstrBot's agent runner.
        final_text: The successful final assistant answer, without reasoning.
        turn_id: Stable identifier of the originating platform event.
        limit: Maximum combined material characters for this turn.
        prompt_template: Exact configured wrapper to exclude after visibility checks.
        source_metadata: Identity of the current input's author, not context authors.

    Returns:
        Source-keyed compact material and the eligible original character count.
    """
    visible: set[str] = set()
    final_visible: set[str] = set()
    for message in messages:
        if isinstance(message, dict):
            role, content = message.get("role"), message.get("content")
            calls, temporary = message.get("tool_calls"), message.get("_no_save")
        else:
            role, content = (
                getattr(message, "role", None),
                getattr(message, "content", None),
            )
            calls, temporary = (
                getattr(message, "tool_calls", None),
                getattr(message, "_no_save", False),
            )
        if temporary:
            continue
        if role == "user":
            visible.update(text_parts(content))
        elif role == "assistant" and not calls:
            final_visible.update(text_parts(content))

    eligible: list[tuple[str, str, str]] = []
    for index, (kind, text) in enumerate(candidates):
        if text and text in visible:
            if kind == "user":
                text = unwrap_prompt(text, prompt_template)
                if not text.strip():
                    continue
            elif is_identity_reminder(text):
                # Current speaker identity and timestamps are already captured
                # in structured metadata; omit repeating boilerplate reminders.
                continue
            # Context blocks can reappear across turns; user utterances are occurrences.
            source = (
                f"context:{hashlib.sha256(text.encode()).hexdigest()}"
                if kind == "context"
                else f"turn:{turn_id}:input:{index}"
            )
            label = (
                "[Current user message; speaker="
                + speaker_label(source_metadata or {})
                + "]\n"
                if kind == "user"
                else "[Additional model-visible context; preserve its own speakers]\n"
            )
            if (
                kind == "context"
                and (source_metadata or {}).get("chat_type") == "group"
            ):
                label += (
                    "[Attribution: nickname-only speakers have UNKNOWN account IDs. "
                    "Omit their personal claims; do not resolve them using the current "
                    "user or identity reminders.]\n"
                )
            eligible.append((source, label, text))
    if final_text and final_text in final_visible:
        eligible.append(
            (
                f"turn:{turn_id}:answer",
                "[Assistant final answer; speaker="
                + speaker_label(source_metadata or {}, assistant=True)
                + "; the bot's own report]\n",
                final_text,
            )
        )
    original_chars = sum(len(label) + len(text) for _, label, text in eligible)
    if not eligible:
        return [], original_chars

    # Reserve space for the final answer and protect user messages from being
    # starved by a large number of additional context blocks.
    has_answer = eligible[-1][0].endswith(":answer")
    input_end = len(eligible) - int(has_answer)
    answer_budget = min(2400, limit // 2) if has_answer and input_end else limit
    input_budget = limit - answer_budget if has_answer else limit

    user_indices = [
        i for i in range(input_end) if not eligible[i][0].startswith("context:")
    ]
    context_indices = [
        i for i in range(input_end) if eligible[i][0].startswith("context:")
    ]
    budgets: dict[int, int] = {}
    if has_answer:
        budgets[len(eligible) - 1] = answer_budget
    if user_indices and context_indices:
        # Allocate user messages first (at least half of input_budget, plus any
        # headroom not needed by compact context blocks) so they are never dropped.
        context_need = sum(
            len(eligible[i][1]) + len(compact_text(eligible[i][2], input_budget))
            for i in context_indices
        )
        user_pool = min(
            input_budget,
            max(input_budget // 2, input_budget - context_need),
        )
        per_user = user_pool // len(user_indices)
        user_used = 0
        for i in user_indices:
            _, label, text = eligible[i]
            budgets[i] = per_user
            body_budget = per_user - len(label)
            if body_budget >= 80 or (
                body_budget > 0 and len(compact_text(text, body_budget)) <= body_budget
            ):
                user_used += len(label) + len(compact_text(text, body_budget))
        remaining_context = max(0, input_budget - user_used)
        per_context = remaining_context // len(context_indices)
        if per_context < 80 + max(len(eligible[i][1]) for i in context_indices):
            leftover = remaining_context
            for i in context_indices:
                _, label, text = eligible[i]
                full_len = len(label) + len(compact_text(text, max(0, leftover)))
                min_needed = min(full_len, len(label) + 80)
                if leftover < min_needed or min_needed <= len(label):
                    budgets[i] = 0
                    continue
                slot = (
                    full_len
                    if full_len <= leftover
                    else min(leftover, max(min_needed, leftover // 2))
                )
                budgets[i] = slot
                leftover -= len(label) + len(compact_text(text, slot - len(label)))
        else:
            for i in context_indices:
                budgets[i] = per_context
    elif user_indices:
        per_user = input_budget // len(user_indices)
        for i in user_indices:
            budgets[i] = per_user
    elif context_indices:
        per_context = input_budget // len(context_indices)
        for i in context_indices:
            budgets[i] = per_context

    result = []
    for idx, (key, label, text) in enumerate(eligible):
        budget = budgets.get(idx, 0)
        body_budget = budget - len(label)
        if body_budget <= 0:
            continue
        compacted = compact_text(text, body_budget)
        if body_budget >= 80 or len(compacted) == len(compact_text(text, limit)):
            # Never cut identity labels while folding or truncating the body.
            result.append((key, label + compacted))
    return result, original_chars
