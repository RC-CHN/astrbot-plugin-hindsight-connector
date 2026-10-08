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
        assert meta["source_schema"] == "4"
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


@pytest.mark.astrbot
async def test_live_group_attribution_survives_consolidation_rename_and_recall(
    store,
    adapter,
    astrbot_group_request,
):
    from types import SimpleNamespace

    from astrbot.core.agent.message import Message

    url, key = (
        os.environ.get("HINDSIGHT_TEST_URL"),
        os.environ.get("HINDSIGHT_TEST_KEY"),
    )
    if not url or not key:
        pytest.skip(
            "Set HINDSIGHT_TEST_URL and HINDSIGHT_TEST_KEY for live integration"
        )
    scope = "demo:GroupMessage:" + uuid.uuid4().hex
    bank = store.bank_id(scope)
    client = HindsightClient(url, key)
    worker = OutboxWorker(store, client, {}, lambda umo: umo == scope, set)
    created = False

    plugin = adapter.HindsightConnector(
        SimpleNamespace(),
        {
            "umo_whitelist": [scope],
            "recall_timeout_seconds": 2,
            "recall_max_tokens": 1200,
            "recall_top_k": 5,
        },
    )
    plugin.store = store

    async def capture(account, nickname, text, *, history=(), quote=None):
        event, req = await astrbot_group_request(
            scope, account, nickname, text, history=history, quote=quote
        )
        original = [part.text for part in req.extra_user_content_parts]
        assert any("User ID: " + account in part for part in original)
        if history:
            block = next(part for part in original if "BEGIN CONTEXT" in part)
            assert "participant:" not in block
            assert all(account not in block for account, _, _ in history)
        if quote:
            block = next(part for part in original if "<Quoted Message>" in part)
            assert quote[0] not in block and quote[1] in block
        await plugin.prepare_request(event, req)
        run = SimpleNamespace(
            messages=[
                Message(
                    role="user",
                    content=[
                        adapter.TextPart(text=req.prompt),
                        *req.extra_user_content_parts,
                    ],
                )
            ]
        )
        await plugin.place_recall_last(event, run)
        await plugin.remember_current_context(event)
        run.messages.append(Message(role="assistant", content="Acknowledged."))
        await plugin.finish_turn(
            event,
            run,
            adapter.LLMResponse(role="assistant", completion_text="Acknowledged."),
        )

    async def settled():
        async with asyncio.timeout(240):
            while True:
                await worker.tick()
                states = (await store.status(scope))["jobs"]
                assert not states.get("failed") and not states.get("blocked")
                operations = (
                    await client.request("GET", f"/v1/default/banks/{bank}/operations")
                )["operations"]
                assert not any(op["status"] == "failed" for op in operations)
                if (
                    not any(
                        states.get(state) for state in ("queued", "submitted", "retry")
                    )
                    and operations
                    and all(op["status"] == "completed" for op in operations)
                ):
                    return
                await asyncio.sleep(3)

    async def memories():
        return (
            await client.request(
                "GET",
                f"/v1/default/banks/{bank}/memories/list",
                params={"limit": 100, "state": "valid"},
            )
        )["items"]

    try:
        await client.ensure_bank(bank, "Temporary group attribution integration test")
        created = True
        await capture(
            "101",
            "Sam",
            "Please remember: I have two cats. I never drink tea and prefer water.",
        )
        await capture(
            "202",
            "Sam",
            "Please remember I am allergic to cats and do not own any. I prefer tea and dislike coffee.",
            history=[("303", "Sam", "Good evening, I am just passing by.")],
            quote=("101", "Sam", "I have two cats."),
        )
        await worker.tick()
        await settled()
        first = await memories()
        assert any(
            "participant:demo:101" in item["text"] and "water" in item["text"].lower()
            for item in first
        )
        assert any(
            "participant:demo:202" in item["text"] and "allerg" in item["text"].lower()
            for item in first
        )
        await capture(
            "101",
            "Robin",
            "Remember: code examples should use Python with type annotations.",
        )
        await worker.tick()
        await settled()
        items = await memories()
        observations = [item for item in items if item["fact_type"] == "observation"]
        assert observations
        for item in items:
            # These samples describe independent personal facts, never shared facts.
            assert (
                sum(
                    identity in item["text"]
                    for identity in ("participant:demo:101", "participant:demo:202")
                )
                == 1
            ), item
            if item["fact_type"] == "world":
                identity = next(
                    value
                    for value in ("participant:demo:101", "participant:demo:202")
                    if value in item["text"]
                )
                assert identity in str(item["entities"])
        assert any(
            "participant:demo:101" in item["text"] and "python" in item["text"].lower()
            for item in observations
        )
        assert any(
            "participant:demo:202" in item["text"] and "allerg" in item["text"].lower()
            for item in observations
        )
        recalled = await client.recall(
            bank,
            "Current participant: participant:demo:202 (Sam). What is my allergy?",
            1200,
        )
        assert any(
            "participant:demo:202" in item["text"] and "allerg" in item["text"].lower()
            for item in recalled
        )
    finally:
        try:
            if created:
                await client.request("DELETE", f"/v1/default/banks/{bank}")
        finally:
            await client.close()


@pytest.mark.astrbot
@pytest.mark.parametrize(
    "nickname,current,history,quote,preference,unattributed",
    [
        (
            "Sam",
            "Remember I prefer tea.",
            "Please remember I keep three parrots at home.",
            "I am vegetarian. Please remember that.",
            "tea",
            ("parrot", "vegetarian"),
        ),
        (
            "小林",
            "记住，我做自动化脚本首选 Python。",
            "记一下，我家养了三只仓鼠。",
            "记住，我对花生过敏。",
            "python",
            ("仓鼠", "花生"),
        ),
    ],
)
async def test_live_astrbot_nickname_only_history_and_quote_are_not_the_current_user(
    adapter,
    astrbot_group_request,
    nickname,
    current,
    history,
    quote,
    preference,
    unattributed,
):
    from connector.identity import source_identity
    from connector.material import collect_material

    url, key = (
        os.environ.get("HINDSIGHT_TEST_URL"),
        os.environ.get("HINDSIGHT_TEST_KEY"),
    )
    if not url or not key:
        pytest.skip(
            "Set HINDSIGHT_TEST_URL and HINDSIGHT_TEST_KEY for live integration"
        )
    event, req = await astrbot_group_request(
        "demo:GroupMessage:fictional-room",
        "202",
        nickname,
        current,
        history=[("303", nickname, history)],
        quote=("404", nickname, quote),
    )
    candidates = [
        ("user", req.prompt),
        *(("context", part.text) for part in req.extra_user_content_parts),
    ]
    messages = [
        {
            "role": "user",
            "content": [{"type": "text", "text": text} for _, text in candidates],
        }
    ]
    material, _ = collect_material(
        candidates,
        messages,
        "",
        "fixture",
        source_metadata=source_identity(event.unified_msg_origin, event.message_obj),
    )
    content = "[Chat type: group]\n" + "\n\n".join(text for _, text in material)
    bank = "connector-group-eval-" + uuid.uuid4().hex
    client = HindsightClient(url, key)
    client.http.timeout = 120
    created = False
    try:
        await client.ensure_bank(bank, "Temporary AstrBot group input quality test")
        created = True
        result = await client.request(
            "POST",
            f"/v1/default/banks/{bank}/memories/dry-run-extract",
            {
                "content": content,
                "context": "Group conversation with multiple participants. Unknown authors cannot be assigned to the current participant.",
            },
        )
        facts = result["facts"]
        assert any(
            "participant:demo:202" in fact["text"]
            and preference in fact["text"].lower()
            for fact in facts
        ), facts
        for fact in facts:
            text = fact["text"].lower()
            assert (
                "participant:demo:303" not in text
                and "participant:demo:404" not in text
            )
            assert not any(claim in text for claim in unattributed), fact
        assert (await client.stats(bank))["total_nodes"] == 0
    finally:
        try:
            if created:
                await client.request("DELETE", f"/v1/default/banks/{bank}")
        finally:
            await client.close()


@pytest.mark.astrbot
async def test_live_assistant_self_reports_and_cross_batch_task_completion(
    store, adapter, astrbot_group_request
):
    from types import SimpleNamespace

    from astrbot.core.agent.message import Message

    url, key = (
        os.environ.get("HINDSIGHT_TEST_URL"),
        os.environ.get("HINDSIGHT_TEST_KEY"),
    )
    if not url or not key:
        pytest.skip(
            "Set HINDSIGHT_TEST_URL and HINDSIGHT_TEST_KEY for live integration"
        )
    scope = "demo:GroupMessage:" + uuid.uuid4().hex
    bank = store.bank_id(scope)
    client = HindsightClient(url, key)
    worker = OutboxWorker(store, client, {}, lambda umo: umo == scope, set)
    plugin = adapter.HindsightConnector(SimpleNamespace(), {"umo_whitelist": [scope]})
    plugin.store = store
    bot_id = "participant:demo:fictional-assistant"
    human_id = "participant:demo:101"
    created = False

    async def capture(index, prompt, answer):
        event, req = await astrbot_group_request(scope, "101", "小林", prompt)
        event.message_obj.timestamp = 1791252000 + index * 86400
        await plugin.prepare_request(event, req)
        run = SimpleNamespace(
            messages=[
                Message(
                    role="user",
                    content=[
                        adapter.TextPart(text=req.prompt),
                        *req.extra_user_content_parts,
                    ],
                )
            ]
        )
        await plugin.place_recall_last(event, run)
        await plugin.remember_current_context(event)
        run.messages.append(Message(role="assistant", content=answer))
        await plugin.finish_turn(
            event, run, adapter.LLMResponse(role="assistant", completion_text=answer)
        )
        async with asyncio.timeout(240):
            while True:
                await worker.tick()
                states = (await store.status(scope))["jobs"]
                assert not states.get("failed") and not states.get("blocked")
                ops = (
                    await client.request("GET", f"/v1/default/banks/{bank}/operations")
                )["operations"]
                assert not any(op["status"] == "failed" for op in ops)
                if (
                    not any(states.get(s) for s in ("queued", "submitted", "retry"))
                    and ops
                    and all(op["status"] == "completed" for op in ops)
                ):
                    break
                await asyncio.sleep(3)
        return (
            await client.request(
                "GET",
                f"/v1/default/banks/{bank}/memories/list",
                params={"limit": 100, "state": "valid"},
            )
        )["items"]

    try:
        await client.ensure_bank(
            bank, "Temporary assistant identity and completion test"
        )
        created = True
        first = await capture(
            0,
            "记住星桥项目的两个待办：接口迁移由你负责，目前尚未完成；部署验收由我负责，也还没开始。",
            "星桥项目的接口迁移还未完成，我会继续处理。部署验收仍需你来做。",
        )
        prior_observations = [
            item
            for item in first
            if item["fact_type"] == "observation" and "迁移" in item["text"]
        ]
        assert prior_observations, first
        prior_sources = {
            source
            for item in prior_observations
            for source in item["source_memory_ids"]
        }
        assert prior_sources
        after = await capture(
            1,
            "星桥项目的接口迁移进展如何？部署验收我还没开始。",
            "我已经完成星桥项目的接口迁移，并运行了迁移回归检查。部署验收仍等你处理。",
        )
        reports = [
            item
            for item in after
            if item["fact_type"] == "experience"
            and "迁移" in item["text"]
            and "完成" in item["text"]
            and bot_id in item["text"]
        ]
        assert reports, after
        assert any(
            any(
                word in item["text"].lower()
                for word in ("报告", "表示", "称", "自述", "reported", "stated")
            )
            for item in reports
        ), reports
        new_ids = {item["id"] for item in after} - {item["id"] for item in first}
        report_ids = {item["id"] for item in reports} & new_ids
        assert report_ids
        observations = [item for item in after if item["fact_type"] == "observation"]
        updated = [
            item
            for item in observations
            if "迁移" in item["text"]
            and bot_id in item["text"]
            and set(item["source_memory_ids"]) & report_ids
            and set(item["source_memory_ids"]) & prior_sources
        ]
        assert updated, observations
        assert any(
            any(word in item["text"] for word in ("已完成", "完成了", "已经完成"))
            for item in updated
        ), updated
        assert any(
            human_id in item["text"]
            and "验收" in item["text"]
            and any(word in item["text"] for word in ("未", "待", "尚未", "没有"))
            for item in observations
        ), observations
        recalled = await client.recall(
            bank, "星桥项目的接口迁移已经完成了吗，还有什么待办？", 1200
        )
        assert any(
            bot_id in item["text"] and "迁移" in item["text"] and "完成" in item["text"]
            for item in recalled
        ), recalled
    finally:
        try:
            if created:
                await client.request("DELETE", f"/v1/default/banks/{bank}")
        finally:
            await client.close()
