"""Opt-in end-to-end check using an isolated, automatically deleted bank."""

import asyncio
import json
import os
import time
import uuid

import pytest

from connector.client import HindsightClient
from connector.worker import OutboxWorker

pytestmark = pytest.mark.live


async def test_live_read_only_diagnosis():
    url, key = (
        os.environ.get("HINDSIGHT_TEST_URL"),
        os.environ.get("HINDSIGHT_TEST_KEY"),
    )
    if not url or not key:
        pytest.skip(
            "Set HINDSIGHT_TEST_URL and HINDSIGHT_TEST_KEY for live integration"
        )
    bank = "connector-probe-" + uuid.uuid4().hex
    client = HindsightClient(url, key)
    invalid = HindsightClient(url, "invalid-test-" + uuid.uuid4().hex)
    try:
        result = await client.diagnose(bank)
        assert result["state"] == "empty" and result["http_status"] == 404
        denied = await invalid.diagnose(bank)
        assert denied["state"] == "error" and denied["http_status"] in {401, 403}
        assert await client.stats(bank) == {}
        assert not client.known_banks
    finally:
        await client.close()
        await invalid.close()


async def test_retain_idempotency_and_recall_against_live_service(store):
    url, key = (
        os.environ.get("HINDSIGHT_TEST_URL"),
        os.environ.get("HINDSIGHT_TEST_KEY"),
    )
    if not url or not key:
        pytest.skip(
            "Set HINDSIGHT_TEST_URL and HINDSIGHT_TEST_KEY for live integration"
        )
    scope = "connector-test:" + uuid.uuid4().hex
    bank = store.bank_id(scope)
    client = HindsightClient(url, key)
    worker = OutboxWorker(store, client, {}, lambda umo: umo == scope, set)
    created = False
    try:
        await client.ensure_bank(bank, "Temporary connector integration test")
        created = True
        content = (
            "[User context]\nMy name is Mira, a fictional integration-test user. "
            "I prefer Python for automation and require type annotations in new Python code. "
            "For the fictional Northwind project, we decided to use PostgreSQL as our database.\n"
            "[Assistant final answer]\nI will follow Mira's Python and type-annotation preferences."
        )
        await store.record(
            scope,
            "test-turn",
            "test-conversation",
            [("test-source", content)],
            len(content),
            time.time(),
            True,
        )
        await worker.tick()
        jobs = await store.due_jobs(float("inf"))
        assert len(jobs) == 1 and jobs[0]["state"] == "submitted"
        job = jobs[0]
        duplicate = await client.request(
            "POST", f"/v1/default/banks/{bank}/memories", json.loads(job["payload"])
        )
        assert duplicate["operation_id"] == job["id"]
        async with asyncio.timeout(240):
            while True:
                await worker.tick()
                counts = (await store.status(scope))["jobs"]
                assert not counts.get("failed") and not counts.get("blocked")
                if counts.get("completed"):
                    break
                await asyncio.sleep(5)
        # Exercise the plugin's default latency budget against the real service.
        async with asyncio.timeout(2):
            recalled = await client.recall(
                bank, "Which programming language does Mira prefer?", 1200
            )
        assert any("python" in item.get("text", "").lower() for item in recalled)
        recent = await client.list_memories(bank)
        assert recent["total"] > 0 and 0 < len(recent["items"]) <= 5
        found = await client.list_memories(bank, query="Python")
        assert any("python" in item.get("text", "").lower() for item in found["items"])
        stats = await client.stats(bank)
        assert stats["bank_id"] == bank and stats["total_nodes"] > 0
        assert (await client.diagnose(bank))["state"] == "ok"
        other = store.bank_id(scope + ":unrelated")
        assert await client.recall(other, "Mira's preferences") == []
        assert (await client.list_memories(other))["total"] == 0
        assert await client.stats(other) == {}
    finally:
        try:
            if created:
                await client.request("DELETE", f"/v1/default/banks/{bank}")
        finally:
            await client.close()
