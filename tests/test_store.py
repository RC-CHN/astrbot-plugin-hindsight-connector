"""Incremental batching, session isolation and restart recovery."""

import json

import pytest

from connector.store import MemoryStore


async def add_turn(
    store, index, *, umo="scope", now=None, content="A new preference", force=False
):
    await store.record(
        umo,
        f"{umo}:{index}",
        "conversation",
        [(f"source:{index}", content)],
        len(content),
        index if now is None else now,
        force,
    )


@pytest.mark.parametrize("count,expected", [(14, 0), (15, 1)])
async def test_completed_round_threshold(store, count, expected):
    for i in range(count):
        await add_turn(store, i)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=100)
    assert len(await store.due_jobs(100)) == expected


async def test_multiple_user_rounds_in_one_increment_reach_threshold_once(store):
    for index in range(13):
        await add_turn(store, index)
    await store.record(
        "scope",
        "multi-user",
        "conversation",
        [("multi", "New material")],
        12,
        14,
        round_count=2,
    )
    assert (await store.status("scope"))["rounds"] == 15
    await store.record(
        "scope",
        "multi-user",
        "conversation",
        [("multi", "New material")],
        12,
        14,
        round_count=2,
    )
    assert (await store.status("scope"))["rounds"] == 15
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=15)
    assert len(await store.due_jobs(15)) == 1
    assert (await store.status("scope"))["rounds"] == 0


async def test_legacy_database_keeps_pending_data_bank_and_queued_payload(tmp_path):
    path = tmp_path / "memory.sqlite3"
    old = MemoryStore(path)
    await old.open()
    await add_turn(old, 1, force=True)
    await old.prepare_batches(enabled=lambda _: True, active=set(), now=10)
    job = (await old.due_jobs(10))[0]
    await add_turn(old, 2, content="Still pending")
    bank = old.bank_id("scope")
    await old.db.execute("ALTER TABLE turns DROP COLUMN round_count")
    await old.db.execute("ALTER TABLE turns DROP COLUMN source_meta")
    await old.close()
    migrated = MemoryStore(path)
    await migrated.open()
    try:
        assert migrated.bank_id("scope") == bank
        assert (await migrated.status("scope"))["rounds"] == 1
        assert (await migrated.due_jobs(10))[0] == job
        await migrated.record(
            "scope", "new", "", [("new", "Two user rounds")], 15, 20, round_count=2
        )
        assert (await migrated.status("scope"))["rounds"] == 3
    finally:
        await migrated.close()
    reopened = MemoryStore(path)
    await reopened.open()
    try:
        assert (await reopened.status("scope"))["rounds"] == 3
    finally:
        await reopened.close()


async def test_batch_keeps_event_times_timezones_and_every_conversation_identity(store):
    from datetime import UTC, datetime

    first = datetime(2026, 10, 7, 17, 30, tzinfo=UTC).timestamp()
    for i, cid in enumerate(("conversation-before-reset", "conversation-after-reset")):
        await store.record(
            "scope",
            f"turn-{i}",
            cid,
            [(f"source-{i}", "Keep this preference")],
            20,
            first + 120 + i * 600,
            force=True,
            round_count=i + 1,
            source_metadata={
                "message_id": f"message-{i}",
                "user_message_at": datetime.fromtimestamp(
                    first + i * 600, UTC
                ).isoformat(),
                "capture_started_at": datetime.fromtimestamp(
                    first + 5 + i * 600, UTC
                ).isoformat(),
                "timezone": "Asia/Shanghai",
            },
        )
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=first + 3600)
    job = (await store.due_jobs(first + 3600))[0]
    item = json.loads(job["payload"])["items"][0]
    meta = item["metadata"]
    assert all(isinstance(value, str) for value in meta.values())
    assert "conversation_id" not in meta
    assert set(json.loads(meta["conversation_ids"])) == {
        "conversation-before-reset",
        "conversation-after-reset",
    }
    assert meta["user_rounds"] == "3" and meta["message_time_coverage"] == "complete"
    assert item["timestamp"] == "2026-10-07T17:40:00+00:00"
    assert meta["batched_at"] == "2026-10-07T18:30:00+00:00"
    origins = json.loads(meta["source_increments"])
    assert [o["message_id"] for o in origins] == ["message-0", "message-1"]
    assert origins[0]["capture_started_at"] == "2026-10-07T17:30:05+00:00"
    assert origins[0]["capture_completed_at"] == "2026-10-07T17:32:00+00:00"
    assert "2026-10-08T01:30:00+08:00" in item["content"]
    assert "Asia/Shanghai" in item["content"]
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=first + 7200)
    assert (await store.due_jobs(first + 7200))[0]["payload"] == job["payload"]


async def test_unknown_platform_time_is_not_invented(store):
    await add_turn(store, 1, now=100, force=True)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=200)
    item = json.loads((await store.due_jobs(200))[0]["payload"])["items"][0]
    assert item["metadata"]["message_time_coverage"] == "partial"
    assert "first_message_at" not in item["metadata"]
    assert "User message time unknown" in item["content"]
    assert "user_message_at" not in json.loads(item["metadata"]["source_increments"])[0]


async def test_idle_resets_at_completion_and_pauses_for_active_agent(store):
    await add_turn(store, 1, now=0)
    await add_turn(store, 2, now=1700)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=1800)
    assert await store.due_jobs(1800) == []
    await store.prepare_batches(enabled=lambda _: True, active={"scope"}, now=5000)
    assert await store.due_jobs(5000) == []
    await add_turn(store, 3, now=5001)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=6800)
    assert await store.due_jobs(6800) == []
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=6801)
    assert len(await store.due_jobs(6801)) == 1


async def test_compacted_char_threshold_and_whitelist(store):
    await add_turn(store, 1, umo="allowed", content="a" * 3000)
    await add_turn(store, 2, umo="allowed", content="b" * 3000)
    await add_turn(store, 3, umo="disabled", content="c" * 6000)
    await store.prepare_batches(
        enabled=lambda umo: umo == "allowed", active=set(), now=10
    )
    jobs = await store.due_jobs(10)
    assert len(jobs) == 1 and jobs[0]["umo"] == "allowed"
    assert store.bank_id("allowed") != store.bank_id("disabled")
    assert (await store.status("disabled"))["chars"] == 6000


async def test_restart_keeps_bank_identity_sources_and_immutable_batch(tmp_path):
    path = tmp_path / "state" / "memory.sqlite3"
    first = MemoryStore(path)
    await first.open()
    await add_turn(first, 1, force=True)
    await first.prepare_batches(enabled=lambda _: True, active=set(), now=10)
    original = (await first.due_jobs(10))[0]
    bank_id = first.bank_id("scope")
    await first.close()
    second = MemoryStore(path)
    await second.open()
    try:
        await add_turn(second, 1, force=True)
        assert second.bank_id("scope") == bank_id
        assert (await second.due_jobs(10))[0] == original
        assert (await second.status("scope"))["rounds"] == 0
        await second.record(
            "scope",
            "new-turn",
            "new-conversation",
            [("source:1", "duplicate"), ("new", "new detail")],
            20,
            20,
            True,
        )
        await second.prepare_batches(enabled=lambda _: True, active=set(), now=20)
        jobs = await second.due_jobs(20)
        assert len(jobs) == 2
        assert "duplicate" not in jobs[1]["payload"]
        assert "new detail" in jobs[1]["payload"]
    finally:
        await second.close()


async def test_force_waits_for_current_final_answer(store):
    await add_turn(store, 1)
    await store.force_flush("scope")
    await store.prepare_batches(enabled=lambda _: True, active={"scope"}, now=100)
    assert not await store.due_jobs(100)
    await add_turn(store, 2, content="FINAL ANSWER", force=True)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=101)
    job = (await store.due_jobs(101))[0]
    assert "FINAL ANSWER" in job["payload"]


async def test_completed_payload_is_cleared_but_deduplication_survives(store):
    await add_turn(store, 1, force=True)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=10)
    job = (await store.due_jobs(10))[0]
    payload = json.loads(job["payload"])
    assert payload["operation_id"] == job["id"]
    assert payload["items"][0]["document_id"] == "astrbot-batch-" + job["id"]
    await store.update_job(job["id"], "completed")
    cursor = await store.db.execute("SELECT payload FROM batches")
    assert (await cursor.fetchone())[0] is None
    cursor = await store.db.execute("SELECT content FROM turns")
    assert (await cursor.fetchone())[0] == ""
    await add_turn(store, 1)
    assert (await store.status("scope"))["jobs"] == {"completed": 1}


async def test_empty_round_never_creates_remote_work(store):
    await store.record("scope", "empty", "", [], 0, 0, True)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=9000)
    assert await store.due_jobs(9000) == []


async def test_backlog_is_split_into_bounded_immutable_documents(store):
    for i in range(5):
        await add_turn(store, i, content="x" * 5900, force=True)
    for _ in range(5):
        await store.prepare_batches(enabled=lambda _: True, active=set(), now=100)
    jobs = await store.due_jobs(100)
    # Timestamps and labels count toward the same document limit as content.
    assert len(jobs) == 5
    assert all(
        len(json.loads(job["payload"])["items"][0]["content"]) <= 12000 for job in jobs
    )
    assert (await store.status("scope"))["rounds"] == 0


async def test_disable_guard_rolls_back_sources_and_turn_at_commit(store):
    calls = 0

    def allowed():
        nonlocal calls
        calls += 1
        return calls == 1

    assert not await store.record(
        "scope", "cancelled", "", [("source", "Must roll back")], 14, 0, allowed=allowed
    )
    for table in ("turns", "sources", "scopes"):
        cursor = await store.db.execute(f"SELECT COUNT(*) FROM {table}")
        assert (await cursor.fetchone())[0] == 0


async def test_pending_pages_are_bounded_isolated_and_read_only(store):
    for i in range(7):
        await add_turn(store, i, content="x" * 1000)
    await add_turn(store, 8, umo="other", content="OTHER SCOPE SECRET")
    before = await store.status("scope")
    page = await store.pending("scope", 1)
    assert page["total"] == 7 and len(page["items"]) == 5
    assert all(len(item["preview"]) <= 201 for item in page["items"])
    assert len((await store.pending("scope", 2))["items"]) == 2
    assert await store.status("scope") == before


async def test_resume_keeps_bank_and_restarts_idle_without_replaying_history(store):
    await add_turn(store, 1, now=0)
    bank = store.bank_id("scope")
    await store.resume_scope("scope", 10000)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=10001)
    assert not await store.due_jobs(10001)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=11800)
    assert len(await store.due_jobs(11800)) == 1
    assert store.bank_id("scope") == bank


async def test_corrupt_source_meta_does_not_block_other_scopes(store):
    await add_turn(store, 1, umo="bad-tz", now=0)
    await add_turn(store, 2, umo="good", now=0)
    async with store.lock:
        await store.db.execute(
            "UPDATE turns SET source_meta=? WHERE umo='bad-tz'",
            (
                '{"user_message_at":"2026-10-08T00:00:00+00:00","timezone":"Invalid/Zone"}',
            ),
        )
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=2000)
    jobs = await store.due_jobs(2000)
    assert {job["umo"] for job in jobs} == {"bad-tz", "good"}
