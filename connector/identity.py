"""Stable participant identities without collecting additional conversation content."""

import json
from urllib.parse import quote


def source_identity(umo: str, message) -> dict[str, str]:
    """Read identity from the event that supplied the visible current input.

    Args:
        umo: Exact AstrBot session scope, including the platform instance.
        message: AstrBot platform message with an optional sender.

    Returns:
        Chat type, platform and available sender identifiers. Unknown authors
        never receive an identity inferred from a nickname or group ID.
    """
    platform, separator, tail = umo.partition(":")
    kind = tail.partition(":")[0] if separator else ""
    result = {
        "chat_type": {"GroupMessage": "group", "FriendMessage": "private"}.get(
            kind, "unknown"
        ),
        "material_schema": "3",
    }
    if separator and platform:
        result["platform_id"] = platform
    sender = getattr(message, "sender", None)
    for attribute, key in (("user_id", "sender_id"), ("nickname", "sender_name")):
        value = getattr(sender, attribute, None)
        if value is not None and str(value):
            result[key] = str(value)
    if result.get("platform_id") and result.get("sender_id"):
        result["participant_id"] = (
            f"participant:{quote(platform, safe='')}:{quote(result['sender_id'], safe='')}"
        )
    return result


def speaker_label(source: dict[str, str]) -> str:
    """Render bounded, quoted identity data for material, queries and recall.

    Args:
        source: Captured identity metadata for the current platform event.

    Returns:
        A JSON label; nicknames are display data, never identity keys.
    """
    return json.dumps(
        {
            "id": source.get("participant_id") or "unknown",
            "nickname": (source.get("sender_name") or "unknown")[:120],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
