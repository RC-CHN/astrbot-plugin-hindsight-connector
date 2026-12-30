"""Exercise opt-in cleanup with a real SQLite database and an in-memory bank."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from connector import maintenance
from connector.client import HindsightClient
from connector.maintenance import DEFAULT_PLAN, Maintenance


@pytest_asyncio.fixture
async def bank(store):
    base = {
        "type": "world",
        "state": "valid",
        "text": "Goes hiking",
        "entities": ["Jo", "Bo"],
        "document_id": "doc",
        "chunk_id": "part",
    }
    ids = [str(uuid4()) for _ in range(4)]
    facts = {mid: {**base, "id": mid} for mid in ids}
    facts[ids[2]]["document_id"] = "other"
    facts[ids[3]]["entities"] = ["Another"]
    writes = []

    def serve(request):
        key = request.url.path.split("/")[-1]
        if key == "stats":
            return httpx.Response(200, json={"failed_consolidation": 12})
        if request.method == "POST":
            writes.append(request.url.path)
            return httpx.Response(
                200, json={"retried_count": 12} if key == "recover" else {}
            )
        if key == "list":
            rows = []
            for fact in facts.values():
                if fact["state"] == "valid":
                    row = dict(fact)
                    row["entities"] = ", ".join(reversed(row["entities"]))
                    row["fact_type"] = row.pop("type")
                    rows.append(row)
            return httpx.Response(200, json={"items": rows, "total": len(rows)})
        if key == "part":
            return httpx.Response(
                200,
                json={
                    "bank_id": store.bank_id("chat"),
                    "document_id": "doc",
                    "chunk_id": key,
                    "chunk_text": "Jo borrowed a bicycle.",
                },
            )
        fact = facts[key]
        if request.method == "PATCH":
            body = json.loads(request.content)
            writes.append(key)
            fact.update(state=body["state"], invalidation_reason=body.get("reason"))
            if body["state"] == "invalidated":
                fact["entities"] = []
        return httpx.Response(200, json=fact)

    client = HindsightClient(
        "https://example.org", "fake", transport=httpx.MockTransport(serve)
    )
    plugin = SimpleNamespace(
        store=store,
        summaries=SimpleNamespace(origin="example"),
        client=client,
        config={"umo_whitelist": ["chat"]},
        enabled=lambda umo: umo == "chat",
        logger=logging.getLogger("cleanup"),
        context=SimpleNamespace(
            get_config=lambda **kwargs: {"timezone": "Asia/Shanghai"},
            get_all_providers=lambda: [
                SimpleNamespace(meta=lambda: SimpleNamespace(id="review"))
            ],
            llm_generate=AsyncMock(
                return_value=SimpleNamespace(
                    completion_text='{"reason":"Wrong speaker"}'
                )
            ),
        ),
    )
    yield plugin, facts, ids, writes
    await client.close()


async def test_schedule_survives_restart_and_restores_only_owned_archives(
    bank, monkeypatch
):
    plugin, facts, ids, writes = bank
    now = datetime(2026, 1, 5, 19, 5, tzinfo=UTC).timestamp()
    monkeypatch.setattr(maintenance, "time", SimpleNamespace(time=lambda: now))
    cleanup = Maintenance(plugin)
    assert (await cleanup.handle("chat", "maintenance", {}))["next"] is None
    plan = dict(DEFAULT_PLAN, enabled=True, weekday=1, archive=True, provider="review")
    await cleanup.handle("chat", "schedule", {"plan": plan})
    due = (await cleanup.handle("chat", "maintenance", {}))["next"]
    assert due == datetime(2026, 1, 12, 19, 0, tzinfo=UTC).timestamp()
    assert not (await cleanup.handle("other", "maintenance", {}))["plan"]["enabled"]
    now = due + 15
    cleanup = Maintenance(plugin)
    await cleanup.tick()
    await asyncio.gather(*cleanup.tasks)
    await cleanup.tick()
    state = await cleanup.handle("chat", "maintenance", {})
    assert len(state["history"]) == 1 and state["next"] > now
    assert writes == [ids[1]]
    assert any(
        not item["peer"] and item["status"] == "pending" for item in state["items"]
    )
    review = {"id": ids[1], "decision": "restore"}
    reason = facts[ids[1]]["invalidation_reason"]
    facts[ids[1]]["invalidation_reason"] = "External review"
    with pytest.raises(ValueError):
        await cleanup.handle("chat", "review", review)
    facts[ids[1]]["invalidation_reason"] = reason
    await cleanup.handle("chat", "review", review)
    assert facts[ids[1]]["state"] == "valid"
    assert writes == [ids[1], ids[1]]


async def test_preview_does_not_write_or_archive_changed_facts(bank):
    plugin, facts, ids, writes = bank
    cleanup = Maintenance(plugin)
    await cleanup.handle(
        "chat", "schedule", {"plan": dict(DEFAULT_PLAN, archive=True, recover=True)}
    )
    await cleanup.handle("chat", "scan", {})
    assert (await cleanup.handle("chat", "scan", {}))["busy"]
    await asyncio.gather(*cleanup.tasks)
    state = await cleanup.handle("chat", "maintenance", {})
    assert [i["id"] for i in state["items"]] == [ids[1]]
    assert not writes
    plugin.context.llm_generate.assert_not_called()
    facts[ids[0]]["text"] = "Changed elsewhere"
    with pytest.raises(ValueError):
        await cleanup.handle("chat", "review", {"id": ids[1], "decision": "archive"})
    assert not writes


async def test_failed_model_review_does_not_block_opted_in_bank_recovery(
    bank, monkeypatch
):
    plugin, _, _, writes = bank
    plugin.context.llm_generate.return_value.completion_text = "invalid JSON"
    now = datetime(2026, 1, 5, 19, 5, tzinfo=UTC).timestamp()
    monkeypatch.setattr(maintenance, "time", SimpleNamespace(time=lambda: now))
    cleanup = Maintenance(plugin)
    plan = dict(DEFAULT_PLAN, enabled=True, provider="review", recover=True)
    await cleanup.handle("chat", "schedule", {"plan": plan})
    now += 86400
    await cleanup.tick()
    await asyncio.gather(*cleanup.tasks)
    bank_path = f"/v1/default/banks/{plugin.store.bank_id('chat')}"
    assert writes == [bank_path + "/consolidation/recover", bank_path + "/consolidate"]
    report = (await cleanup.handle("chat", "maintenance", {}))["history"][0]
    assert report["review_errors"] > 0
    assert report["recovered"] == 12 and report["archived"] == 0


async def test_reversed_duplicate_order_preserves_canonical_peer(bank):
    plugin, facts, ids, _ = bank
    cleanup = Maintenance(plugin)
    await cleanup.handle("chat", "scan", {})
    await asyncio.gather(*cleanup.tasks)
    first = await cleanup.handle("chat", "maintenance", {})
    assert [item["id"] for item in first["items"]] == [ids[1]]
    assert first["items"][0]["peer"] == ids[0]

    # Reverse bank iteration order so ids[1] is returned before ids[0] on scan 2.
    reversed_facts = {k: facts[k] for k in reversed(list(facts))}
    facts.clear()
    facts.update(reversed_facts)
    await cleanup.handle("chat", "scan", {})
    await asyncio.gather(*cleanup.tasks)
    second = await cleanup.handle("chat", "maintenance", {})
    assert [item["id"] for item in second["items"]] == [ids[1]]
