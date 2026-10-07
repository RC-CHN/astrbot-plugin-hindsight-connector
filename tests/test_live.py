"""Opt-in end-to-end check using an isolated, automatically deleted bank."""

import asyncio
import json
import os
import time
import uuid

import pytest

from connector.client import HindsightClient
from connector.policy import RETAIN_DEFAULTS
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
        config = await client.request("GET", f"/v1/default/banks/{bank}/config")
        for setting, value in RETAIN_DEFAULTS.items():
            assert config["config"][setting] == value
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
            source_metadata={
                "message_id": "fictional-message",
                "user_message_at": "2026-10-07T17:00:00+00:00",
                "timezone": "Asia/Shanghai",
                "sender_id": "fictional-mira",
            },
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
        document_id = json.loads(job["payload"])["items"][0]["document_id"]
        document = await client.request(
            "GET", f"/v1/default/banks/{bank}/documents/{document_id}"
        )
        meta = document["document_metadata"]
        assert meta["source_schema"] == "2"
        assert meta["message_time_coverage"] == "complete"
        origin = json.loads(meta["source_increments"])[0]
        assert origin["message_id"] == "fictional-message"
        assert origin["sender_id"] == "fictional-mira"
        assert origin["user_message_at"] == "2026-10-07T17:00:00+00:00"
        assert "2026-10-08T01:00:00+08:00" in document["original_text"]
        # Wait for consolidation as well, so cleanup cannot race background jobs.
        async with asyncio.timeout(240):
            while True:
                operations = await client.request(
                    "GET", f"/v1/default/banks/{bank}/operations"
                )
                entries = operations["operations"]
                assert not any(item["status"] == "failed" for item in entries)
                if entries and all(item["status"] == "completed" for item in entries):
                    break
                await asyncio.sleep(3)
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
        assert stats["nodes_by_fact_type"].get("observation", 0) > 0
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


@pytest.mark.parametrize(
    "case,content",
    [
        (
            "idle",
            "[User] Hello, I'm bored right now. I restarted the app.\n[Assistant] Hello! I am pouring you imaginary coffee. The project list is empty.\n[User] Haha, thanks.",
        ),
        (
            "preferences",
            "[User] My name is Mira. I used to like tea, but now I dislike tea and prefer water. Remember: code examples should use Python with type annotations.\n[Assistant] Perhaps you should also use Rust.\n[User] I have not decided about Rust.",
        ),
        (
            "date",
            "[User message at 2026-10-08T01:40:00+08:00 (Asia/Shanghai)]\n[User] Please remember I have an Atlas design review with Ava next Tuesday at 3pm.",
        ),
        (
            "correction",
            "[User] Aurora's chat memory service is deployed. The project board is a separate service.\n[Assistant] The memory service manages the server inventory.\n[User] That is incorrect. The memory service only stores chat memories. The project board manages inventory. They are separate systems.",
        ),
    ],
)
async def test_live_extraction_selectivity(case, content):
    url, key = (
        os.environ.get("HINDSIGHT_TEST_URL"),
        os.environ.get("HINDSIGHT_TEST_KEY"),
    )
    if not url or not key:
        pytest.skip(
            "Set HINDSIGHT_TEST_URL and HINDSIGHT_TEST_KEY for live integration"
        )
    bank = "connector-eval-" + uuid.uuid4().hex
    client = HindsightClient(url, key)
    client.http.timeout = 120
    created = False
    try:
        await client.ensure_bank(bank, "Temporary extraction quality test")
        created = True
        response = await client.request(
            "POST",
            f"/v1/default/banks/{bank}/memories/dry-run-extract",
            {
                "content": content,
                "context": "Fictional conversation. Preserve source attribution. Metadata is not itself a memory.",
                "timestamp": "2026-10-08T01:40:00+08:00",
            },
        )
        facts = response["facts"]
        texts = "\n".join(fact["text"] for fact in facts).lower()
        if case == "idle":
            assert not facts
        elif case == "preferences":
            assert "python" in texts and "water" in texts
            assert "annotation" in texts and (
                "dislike" in texts or "no longer" in texts
            )
        elif case == "date":
            assert "atlas" in texts and "ava" in texts
            assert any(
                (fact.get("occurred_start") or "").startswith("2026-10-13T15:00")
                for fact in facts
            )
        else:
            assert "inventory" in texts and "board" in texts and "memory" in texts
            assert "separate" in texts or "distinct" in texts or "only" in texts
        # A dry run must not create any facts, observations or retain operations.
        assert (await client.stats(bank))["total_nodes"] == 0
        assert not (
            await client.request("GET", f"/v1/default/banks/{bank}/operations")
        )["operations"]
    finally:
        try:
            if created:
                await client.request("DELETE", f"/v1/default/banks/{bank}")
        finally:
            await client.close()
