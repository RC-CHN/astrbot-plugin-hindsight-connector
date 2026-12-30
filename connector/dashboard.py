"""Session-scoped actions for the embedded AstrBot dashboard."""

import asyncio
import time
from types import SimpleNamespace
from urllib.parse import quote
from uuid import UUID

from .client import HindsightError
from .identity import source_identity
from .recall import ShownMemories, pack_memories, recall_query, topic_input

ROUTE = "/astrbot_plugin_hindsight_connector/memory/<action>"
PAGE_SIZE = 10
_NO_CACHE = {"Cache-Control": "private, no-store"}


def _field(data, name, limit):
    value = data.get(name, "")
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    return value.strip()


def _memory(row):
    # Return only fields consumed by the view. Retain metadata can contain
    # identifiers, configuration, or raw inputs unrelated to this fact.
    return {
        "id": row.get("id"),
        "type": row.get("fact_type") or row.get("type"),
        "text": row.get("text", ""),
        "date": row.get("occurred_start") or row.get("date") or row.get("mentioned_at"),
        "mentioned": row.get("mentioned_at"),
        "proofs": len(row.get("source_memory_ids") or []) or row.get("proof_count", 0),
        "failed": bool(row.get("consolidation_failed_at")),
    }


async def _detail(client, bank, memory_id):
    row = await client.request("GET", f"/v1/default/banks/{bank}/memories/{memory_id}")
    if row.get("id") != memory_id or row.get("state", "valid") != "valid":
        raise HindsightError(404)
    detail = _memory(row)
    entities = row.get("entities") or []
    if isinstance(entities, str):
        entities = entities.split(", ")
    detail["entities"] = [v for v in entities if isinstance(v, str)]
    detail["sources"] = [
        _memory(s) for s in row.get("source_memories") or [] if isinstance(s, dict)
    ]
    chunk_id = row.get("chunk_id")
    document = row.get("document_id")
    if chunk_id and document:
        # A chunk is global in Hindsight. Resolve the ID from the authorized
        # fact only, and verify both owners before releasing any source text.
        try:
            chunk = await client.request(
                "GET", f"/v1/default/chunks/{quote(chunk_id, safe='')}"
            )
        except HindsightError as exc:
            if exc.status != 404:
                raise
        else:
            if (
                chunk.get("bank_id") == bank
                and chunk.get("document_id") == document
                and chunk.get("chunk_id") == chunk_id
            ):
                detail["source"] = chunk.get("chunk_text", "")
    return detail


async def _preview(plugin, umo, body):
    question = _field(body, "question", 500)
    if not question:
        raise ValueError
    previous = _field(body, "previous", 1200)
    sender = SimpleNamespace(
        user_id=_field(body, "sender", 120), nickname=_field(body, "nickname", 120)
    )
    source = source_identity(umo, SimpleNamespace(sender=sender))
    contexts = [{"role": "user", "content": previous}] if previous else []
    query = recall_query(question, contexts, [], source)
    topic = (
        topic_input(question, [], "", "")
        if source["chat_type"] in ("group", "private")
        else None
    )
    start = time.monotonic()
    facts, summary, sources = await plugin._recall_material(umo, query, topic=topic)
    shown = ShownMemories()
    packed, count, omitted = pack_memories(
        facts, summary, top_k=plugin.config["recall_top_k"], shown=shown
    )
    return {
        "query": query,
        "topic": topic[0] if "topic" in sources["facts"] else "",
        "elapsed_ms": round((time.monotonic() - start) * 1000),
        "sources": sources,
        "count": count,
        "omitted": omitted,
        "candidates": len(facts),
        "selected": [
            _memory(item)
            for item in facts
            if isinstance(item, dict) and item.get("id") in shown.selected_ids
        ],
        "body": packed,
        "summary": shown.summary,
    }


async def _dispatch(plugin, umo, action, body):
    bank = plugin.store.bank_id(umo)
    client = plugin.client
    if action in {"maintenance", "schedule", "scan", "review"}:
        return await plugin.maintenance.handle(umo, action, body)
    if action in {"trend", "graph"}:
        path = "/entities/graph"
        params = {"limit": 42}
        if action == "trend":
            period = body.get("period", "7d")
            if period not in ("7d", "30d"):
                raise ValueError
            path = "/stats/memories-timeseries"
            params = {"period": period, "time_field": "created_at"}
        try:
            result = await client.request(
                "GET", f"/v1/default/banks/{bank}{path}", params=params
            )
        except HindsightError as exc:
            if exc.status != 404:
                raise
            result = {}
        if action == "trend":
            return {
                "buckets": [
                    {
                        k: b.get(k)
                        for k in ("time", "world", "experience", "observation")
                    }
                    for b in result.get("buckets", [])
                ]
            }
        return {
            "nodes": [
                {k: n["data"][k] for k in ("id", "label", "mentionCount")}
                for n in result.get("nodes", [])
            ],
            "edges": [
                {k: e["data"][k] for k in ("source", "target", "weight")}
                for e in result.get("edges", [])
            ],
        }
    if action in {"browse", "pending"}:
        page = body.get("page", 1)
        if type(page) is not int or not 1 <= page <= 10000:
            raise ValueError
        if action == "pending":
            return await plugin.store.pending(umo, page)
        kind = _field(body, "kind", 20)
        if kind not in {"", "world", "experience", "observation", "failed"}:
            raise ValueError
        entity = _field(body, "entity", 36)
        result = await client.list_memories(
            bank,
            query=_field(body, "query", 200),
            page=page,
            kind=kind,
            limit=PAGE_SIZE,
            entity=str(UUID(entity)) if entity else "",
        )
        return {
            "items": [_memory(m) for m in result["items"]],
            "total": result["total"],
            "limit": PAGE_SIZE,
        }
    if action == "overview":
        local = await plugin.store.status(umo)
        stats = await client.stats(bank)
        types = stats.get("nodes_by_fact_type", {})
        return {
            "counts": {
                kind: types.get(kind, 0)
                for kind in ("world", "experience", "observation")
            },
            "documents": stats.get("total_documents", 0),
            "pending": stats.get("pending_consolidation", 0),
            "failed": stats.get("failed_consolidation", 0),
            "last_write": stats.get("last_memory_write_at"),
            "last_consolidated": stats.get("last_consolidated_at"),
            "queue": {
                k: local[k] for k in ("jobs", "rounds", "chars", "last_activity")
            },
            "thresholds": {
                k: plugin.config[k]
                for k in ("batch_rounds", "batch_chars", "idle_minutes")
            },
        }
    if action == "summary":
        enabled = plugin.summaries.wanted(umo)
        model = await plugin.summaries.read(umo, fresh=True) if enabled else None
        model = model or {}
        return {
            "enabled": enabled,
            "content": model.get("content", ""),
            "refreshed": model.get("last_refreshed_at"),
            "stale": bool(model.get("is_stale")),
            "failed": bool(model.get("last_refresh_failed_at")),
            "schedule": (model.get("trigger") or {}).get("refresh_cron"),
        }
    if action == "detail":
        return await _detail(client, bank, str(UUID(_field(body, "id", 36))))
    if action == "recall":
        return await _preview(plugin, umo, body)
    if action == "snapshot":
        snapshot = plugin.recalls.get(umo) or {}
        return {
            k: snapshot.get(k)
            for k in (
                "at",
                "status",
                "count",
                "query",
                "body",
                "elapsed_ms",
                "sources",
                "omitted",
            )
        }
    raise ValueError


async def dashboard_response(plugin, action: str):
    """Handle a Dashboard bridge call within one explicitly enabled session.

    Args:
        plugin: Running connector instance.
        action: Named view operation from the registered route.

    Returns:
        Private, non-cacheable JSON for the signed-in Dashboard owner.
    """
    from astrbot.api.web import error_response, json_response, request

    owner = plugin.context.get_config().get("dashboard", {}).get("username")
    if not owner or request.username != owner:
        return error_response(
            "请使用 AstrBot 管理员账号登录。", status_code=403, headers=_NO_CACHE
        )
    if (request.content_type or "").partition(";")[
        0
    ].strip().lower() != "application/json":
        return error_response("请使用 JSON 请求。", status_code=415, headers=_NO_CACHE)
    if action == "sessions":
        allowed = plugin.config.get("umo_whitelist", [])
        sessions = (
            [
                {"umo": umo, "type": source_identity(umo, None)["chat_type"]}
                for umo in dict.fromkeys(
                    u for u in allowed if isinstance(u, str) and u.strip()
                )
            ]
            if isinstance(allowed, list)
            else []
        )
        return json_response(
            {"sessions": sessions, "configured": bool(plugin.client)}, headers=_NO_CACHE
        )
    body = await request.json()
    umo = body.get("umo") if isinstance(body, dict) else None
    if not isinstance(umo, str) or not umo.strip() or not plugin.enabled(umo):
        return error_response("会话未启用。", status_code=403, headers=_NO_CACHE)
    if not plugin.client:
        return error_response(
            "请配置 Hindsight 服务并重载插件。", status_code=503, headers=_NO_CACHE
        )
    try:
        async with asyncio.timeout(18 if action == "recall" else 8):
            result = await _dispatch(plugin, umo, action, body)
    except ValueError:
        return error_response("请检查输入内容和页码。", headers=_NO_CACHE)
    except TimeoutError:
        return error_response("读取超时，请重试。", status_code=504, headers=_NO_CACHE)
    except (KeyError, TypeError, AttributeError):
        return error_response("无法解析返回数据。", status_code=502, headers=_NO_CACHE)
    except HindsightError as exc:
        if exc.status == 404:
            return error_response(
                "未找到这条记忆。", status_code=404, headers=_NO_CACHE
            )
        return error_response(
            "Hindsight 服务暂时不可用。", status_code=502, headers=_NO_CACHE
        )
    if not plugin.enabled(umo) or request.username != plugin.context.get_config().get(
        "dashboard", {}
    ).get("username"):
        return error_response("会话权限已变更。", status_code=403, headers=_NO_CACHE)
    return json_response(result, headers=_NO_CACHE)
