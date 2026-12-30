"""Bounded recall queries and complete, attributed memory items."""

import json
import re
from dataclasses import dataclass, field

from .identity import speaker_label
from .material import is_identity_reminder, text_parts, unwrap_prompt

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
QUOTE_TERMS = re.compile(
    r"(?<![a-z0-9_])[a-z][a-z0-9_.+-]{1,20}|[0-9]{2,5}[a-zA-Z]{1,4}", re.I
)
QUOTE_STOP_WORDS = frozenset(
    "的话 的确 这里 这么 大概 这种 那个 这个 他们 这是 还是 怎么 我们 其实 现在 "
    "一个 真的 只能 一下 直接 然后 所以 之后 但是 可以 感觉 东西 上面 里面 你们 "
    "这边 只要 当时 已经 因为 应该 确实 就是 说法 还有".split()
)


_WRAPPER_TAG = re.compile(r"</?hindsight_memory>", re.IGNORECASE)


def sanitize_memory_text(text: str) -> str:
    """Neutralize wrapper tags and forged provenance headers in untrusted text."""
    return _WRAPPER_TAG.sub(
        lambda match: match.group(0).replace("<", "&lt;").replace(">", "&gt;"),
        text.replace("[Memory provenance:", "[Quoted memory provenance:"),
    )


def topic_input(prompt, extra_parts, template, self_mention) -> tuple[str, str]:
    """Prepare the current text and explicit quote without searching group chatter.

    Args:
        prompt: Prepared user request.
        extra_parts: Model-visible content supplied by AstrBot.
        template: Configured prompt template for this conversation.
        self_mention: Bot mention verified against the event's account ID.

    Returns:
        Bounded question and quote, before CPU-bound keyword extraction.
    """
    current = unwrap_prompt(prompt or "", template).strip()
    if self_mention and self_mention in current[:32]:
        current = current.replace(self_mention, "", 1).strip()
    question = current.encode()[:800].decode("utf-8", errors="ignore")
    for part in text_parts(extra_parts):
        if part.startswith("<Quoted Message>") and part.endswith("</Quoted Message>"):
            body = part.removeprefix("<Quoted Message>").removesuffix(
                "</Quoted Message>"
            )
            body = re.sub(r"^\([^)\n]{1,75}\):\s*", "", body.strip()).strip()
            if self_mention:
                body = body.replace(self_mention, "").strip()
            # Drop leading media/empty placeholders (e.g. "[Image]\n[Image Caption...]")
            # while keeping any trailing caption or text lines.
            useful = [
                line
                for line in body.splitlines()
                if line.strip()
                and (
                    line.strip().startswith("[Image Caption")
                    or not line.strip().startswith(
                        ("[Image", "[图片", "<image", "[Empty Text]")
                    )
                )
            ]
            cleaned = "\n".join(useful).strip()
            if cleaned:
                return question, cleaned[:360]
    return question, ""


def quoted_query(question: str, quote: str) -> str:
    """Add short lexical anchors from an explicit reply in a worker thread.

    Args:
        question: Current question without the bot mention.
        quote: Bounded quoted text without the speaker frame.

    Returns:
        A query of at most 1200 UTF-8 bytes, prioritizing the question.
    """
    from jieba.analyse import extract_tags

    tags = extract_tags(
        quote, topK=12, allowPOS=("n", "ns", "nz", "nr", "nrt", "nt", "eng", "vn")
    )
    terms = dict.fromkeys(
        word
        for word in QUOTE_TERMS.findall(quote)[:4] + tags
        if word.lower() not in QUOTE_STOP_WORDS
        and word not in question
        and len(word) > 1
        and not word.isnumeric()
    )
    anchors = " ".join(list(terms)[:7]) or quote[:80]
    return (question + "\n" + anchors).encode()[:1200].decode("utf-8", errors="ignore")


def merge_recall(primary: list, contextual: list) -> list[dict]:
    """Keep three topic hits first, then fuse remaining ranks within one bank.

    Args:
        primary: Results for the current topic.
        contextual: Results for the original participant-aware query.

    Returns:
        Unique candidates in injection order. Tied scores favor the topic.
    """
    scores = {}
    items = {}
    pinned = []
    for rows, weight in ((primary, 1.0), (contextual, 0.72)):
        seen = set()
        for rank, row in enumerate(rows):
            if not isinstance(row, dict) or not isinstance(row.get("text"), str):
                continue
            if not row["text"].strip():
                continue
            key = row.get("id")
            if not isinstance(key, str) or not key:
                # Missing IDs must never collapse facts about different speakers.
                key = (weight, rank)
            if key in seen:
                continue
            seen.add(key)
            items.setdefault(key, row)
            scores[key] = scores.get(key, 0.0) + weight / (5 + rank)
            if rows is primary and len(pinned) < 3:
                pinned.append(key)
    order = sorted(scores, key=scores.get, reverse=True)
    return [items[key] for key in dict.fromkeys(pinned + order)]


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
        if is_identity_reminder(text):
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
        candidate_prefix = (
            "Group conversation. Current participant: "
            + speaker_label(source)
            + "\nTheir current message (I/me refers to this participant):\n"
        )
        if len(candidate_prefix.encode()) <= 600:
            prefix = candidate_prefix
    max_current_bytes = max(120, min(800, 1200 - len(prefix.encode())))
    current = current.encode()[:max_current_bytes].decode("utf-8", errors="ignore")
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
            if per_block >= 40:
                context = "\n".join(
                    text.encode()[:per_block].decode("utf-8", errors="ignore")
                    for text in recent
                ).strip()
                if context:
                    query += lead + context
    return query.encode()[:1200].decode("utf-8", errors="ignore")


@dataclass
class ShownMemories:
    """Remember only complete items delivered within one agent turn."""

    statements: set[tuple[str, str | None, str | None]] = field(default_factory=set)
    selected_ids: set[str] = field(default_factory=set)
    source_ids: set[str] = field(default_factory=set)
    summary: bool = False


def pack_memories(results, summary="", *, top_k=5, limit=4800, shown=None):
    """Fit whole facts with bounded provenance; never cut a fact mid-statement.

    Args:
        results: Server results in relevance order.
        summary: Already bounded saved summary, including freshness metadata.
        top_k: Maximum number of selected facts.
        limit: Shared character budget for facts and summary.
        shown: Optional turn-local record of delivered items, updated in place.

    Returns:
        Body, number of selected facts and number omitted for size.
    """
    if shown is None:
        shown = ShownMemories()
    summary = summary if not shown.summary and len(summary) <= limit else ""
    remaining = limit - len(summary) - (2 if summary else 0)
    blocks, omitted = [], 0
    for result in results:
        if not isinstance(result, dict):
            continue
        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        text = sanitize_memory_text(text.strip())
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
        if identity in shown.statements:
            continue
        # An observation and its original fact can arrive via different queries.
        # Only suppress a duplicate when its counterpart actually fits the prompt.
        item_id = result.get("id")
        sources = result.get("source_fact_ids")
        source_ids = (
            {key for key in sources if isinstance(key, str) and key}
            if isinstance(sources, list)
            else set()
        )
        if (
            isinstance(item_id, str)
            and (item_id in shown.selected_ids or item_id in shown.source_ids)
        ) or source_ids & shown.selected_ids:
            continue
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
        shown.statements.add(identity)
        if isinstance(item_id, str) and item_id:
            shown.selected_ids.add(item_id)
        shown.source_ids.update(source_ids)
        remaining -= cost
        if len(blocks) >= top_k:
            break
    body = "\n\n".join(part for part in ("\n\n".join(blocks), summary) if part)
    if summary:
        shown.summary = True
    return body, len(blocks), omitted
