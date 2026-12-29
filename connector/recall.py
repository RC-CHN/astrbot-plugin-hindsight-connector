"""Bounded recall queries and complete, attributed memory items."""

import json
import re

from .identity import speaker_label
from .material import text_parts, unwrap_prompt

FOLLOW_UP = re.compile(
    r"那|这个|那个|之前|刚才|他|她|它|继续|还有|然后|怎么样|怎么了|"
    r"\b(it|that|they|he|she|them|those|same|earlier|before|continue)\b",
    re.IGNORECASE,
)
GROUP_HISTORY_HEADER = (
    "<system_reminder>You are in a group chat. "
    "Belows are group chat context after your last reply:\n--- BEGIN CONTEXT---\n"
)
GROUP_HISTORY_FOOTER = "\n--- END CONTEXT ---\n</system_reminder>"


def _query_context_texts(content):
    """Read known AstrBot context frames without searching identity/time boilerplate."""
    for text in text_parts(content):
        if text.startswith(GROUP_HISTORY_HEADER) and text.endswith(
            GROUP_HISTORY_FOOTER
        ):
            # The host supplies these records. Keep their existing speaker labels;
            # no nickname-to-account inference or extra platform history lookup.
            records = text[len(GROUP_HISTORY_HEADER) : -len(GROUP_HISTORY_FOOTER)]
            yield from records.splitlines()[-2:]
            continue
        if text.startswith("<system_reminder>") and text.endswith("</system_reminder>"):
            lines = text[
                len("<system_reminder>") : -len("</system_reminder>")
            ].splitlines()
            if lines and all(
                line.startswith(("User ID: ", "Group name: ", "Current datetime: "))
                for line in lines
            ):
                continue
        yield text


def recall_query(prompt, contexts, extra_parts, source, template="") -> str:
    """Use a little visible context for follow-ups without guessing speakers.

    Args:
        prompt: Current prepared user text.
        contexts: Existing model-visible conversation messages.
        extra_parts: Additional text already supplied to this request.
        source: Identity of the current event, not of historical speakers.
        template: Exact configured prompt wrapper to remove.

    Returns:
        A query bounded to 1200 UTF-8 bytes, preserving the current question.
    """
    current = unwrap_prompt(prompt or "", template).strip()
    if not current:
        return ""
    # Bound bytes as well as characters: long Chinese queries cost more tokens
    # than an equally sized English query. Do not invent a tokenizer guarantee.
    current = current.encode()[:800].decode("utf-8", errors="ignore")
    prefix = ""
    if source.get("chat_type") == "group":
        prefix = (
            "Group conversation. Current participant: "
            + speaker_label(source)
            + "\nTheir current message (I/me refers to this participant):\n"
        )
    query = prefix + current
    if len(current) <= 16 or FOLLOW_UP.search(current):
        previous = []
        for message in contexts or []:
            if isinstance(message, dict):
                role, content = message.get("role"), message.get("content")
                temporary = message.get("_no_save", False)
                calls = message.get("tool_calls")
            else:
                role, content = (
                    getattr(message, "role", None),
                    getattr(message, "content", None),
                )
                temporary = getattr(message, "_no_save", False)
                calls = getattr(message, "tool_calls", None)
            if temporary or calls or role not in {"user", "assistant"}:
                continue
            for text in _query_context_texts(content):
                text = unwrap_prompt(text, template) if role == "user" else text
                if text.strip() and text.strip() != current:
                    previous.append(f"Previous {role}: {text.strip()}")
        previous.extend(
            "Quoted context: " + text for text in _query_context_texts(extra_parts)
        )
        if previous:
            lead = "\nEarlier context (speakers remain independent; identity only if stated):\n"
            remaining = max(0, 1200 - len((query + lead).encode()))
            # Preserve the role/speaker at the start of each recent block. Taking
            # an arbitrary tail could cut away identity and leave a bare "I".
            recent = previous[-2:]
            per_block = max(0, (remaining - len(recent) + 1) // len(recent))
            context = "\n".join(
                text.encode()[:per_block].decode("utf-8", errors="ignore")
                for text in recent
            ).strip()
            if context:
                query += lead + context
    return query.encode()[:1200].decode("utf-8", errors="ignore")


def pack_memories(results, summary="", *, top_k=5, limit=4800):
    """Fit whole facts with bounded provenance; never cut a fact mid-statement.

    Args:
        results: Server results in relevance order.
        summary: Already bounded saved summary, including freshness metadata.
        top_k: Maximum number of selected facts.
        limit: Shared character budget for facts and summary.

    Returns:
        Body, number of selected facts and number omitted for size.
    """
    summary = summary if len(summary) <= limit else ""
    remaining = limit - len(summary) - (2 if summary else 0)
    blocks, seen, omitted = [], set(), 0
    for result in results:
        if not isinstance(result, dict):
            continue
        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        text = text.strip()
        provenance = {}
        for key in ("type", "occurred_start", "occurred_end", "mentioned_at"):
            value = result.get(key)
            if isinstance(value, str) and value and len(value) <= 64:
                provenance[key] = value
        metadata = result.get("metadata")
        if isinstance(metadata, dict):
            for key in ("participant_id", "assistant_participant_id", "chat_type"):
                value = metadata.get(key)
                if isinstance(value, str) and value:
                    # A shortened ID names a different subject. Let the whole
                    # item fit or be omitted rather than manufacture a partial ID.
                    provenance[key] = value
        identity = (
            text,
            provenance.get("participant_id"),
            provenance.get("assistant_participant_id"),
        )
        if identity in seen:
            continue
        seen.add(identity)
        header = (
            "[Memory provenance: "
            + json.dumps(provenance, ensure_ascii=False, separators=(",", ":"))
            + "]\n"
            if provenance
            else ""
        )
        block = header + text
        cost = len(block) + (2 if blocks else 0)
        if cost > remaining:
            omitted += 1
            continue
        blocks.append(block)
        remaining -= cost
        if len(blocks) >= top_k:
            break
    body = "\n\n".join(part for part in ("\n\n".join(blocks), summary) if part)
    return body, len(blocks), omitted
