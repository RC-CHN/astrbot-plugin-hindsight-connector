"""Opt-in Mental Model integration using real AstrBot group-context builders."""

import asyncio
import os
import uuid
from types import SimpleNamespace

import pytest

from connector.client import HindsightClient
from connector.summary import DEFAULT_SUMMARY_PROMPT, MODEL_ID, SummaryManager
from connector.worker import OutboxWorker

pytestmark = pytest.mark.live


async def test_live_summary_lifecycle_and_group_ownership(
    store, adapter, astrbot_group_request
):
    from astrbot.core.agent.message import Message

    url, key = (
        os.environ.get("HINDSIGHT_TEST_URL"),
        os.environ.get("HINDSIGHT_TEST_KEY"),
    )
    if not url or not key:
        pytest.skip(
            "Set HINDSIGHT_TEST_URL and HINDSIGHT_TEST_KEY for live integration"
        )
    scope = "summary-test:GroupMessage:" + uuid.uuid4().hex
    bank = store.bank_id(scope)
    client = HindsightClient(url, key)
    config = {"umo_whitelist": [scope], "summary_enabled": True}
    manager = SummaryManager(
        store, client, config, lambda umo: umo in config["umo_whitelist"]
    )
    worker = OutboxWorker(
        store, client, {"batch_rounds": 1}, lambda umo: umo == scope, set
    )
    plugin = adapter.HindsightConnector(SimpleNamespace(), config)
    plugin.store = store
    created = False

    async def wait_operations():
        async with asyncio.timeout(300):
            while True:
                await worker.tick()
                operations = (
                    await client.request(
                        "GET",
                        f"/v1/default/banks/{bank}/operations",
                        params={"limit": 100},
                    )
                )["operations"]
                assert not any(op["status"] == "failed" for op in operations), [
                    (op["task_type"], op["status"]) for op in operations
                ]
                if operations and all(
                    op["status"] in {"completed", "cancelled"} for op in operations
                ):
                    return
                await asyncio.sleep(3)

    async def capture(account, nickname, question, answer):
        event, req = await astrbot_group_request(scope, account, nickname, question)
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
        run.messages.append(Message(role="assistant", content=answer))
        await plugin.finish_turn(
            event,
            run,
            adapter.LLMResponse(role="assistant", completion_text=answer),
        )

    try:
        await client.ensure_bank(bank, "Temporary summary lifecycle integration test")
        created = True
        for account, nickname, question, answer in (
            (
                "101",
                "小林",
                "星桥项目的部署验收由我负责，尚未开始；我固定偏好 Python 和类型注解，请记住。",
                "已记录，小林负责星桥项目验收，尚未开始。",
            ),
            (
                "202",
                "小林",
                "我是另一个同名成员，我长期偏好 TypeScript。你负责的星桥接口迁移现在怎么样？",
                "我已经完成星桥项目的接口迁移；部署验收仍由账号 101 的小林负责，尚未开始。",
            ),
        ):
            await capture(account, nickname, question, answer)
        await wait_operations()
        nodes = (await client.stats(bank))["total_nodes"]
        assert nodes > 0
        operation = await manager.sync(scope)
        assert operation["operation_id"]
        await wait_operations()
        model = await manager.read(scope, fresh=True)
        assert (
            model["id"] == MODEL_ID and model["source_query"] == DEFAULT_SUMMARY_PROMPT
        )
        assert model["trigger"]["refresh_cron"] == "0 */12 * * *"
        text = model["content"]
        assert "participant:summary-test:101" in text and "Python" in text
        assert "participant:summary-test:202" in text and "TypeScript" in text
        assert "participant:summary-test:fictional-assistant" in text and "迁移" in text
        assert "验收" in text and any(word in text for word in ("尚未", "待", "未开始"))
        assert (await client.stats(bank))["total_nodes"] == nodes
        before = await manager.latest_operation(scope)
        await manager.tick()
        assert (await manager.latest_operation(scope))["id"] == before["id"]
        config["umo_whitelist"] = []
        await manager.tick()
        paused = await client.request(
            "GET", manager.path(scope), params={"detail": "content"}
        )
        assert paused["trigger"]["refresh_cron"] is None and paused["content"] == text
        assert await manager.read(scope) is None
        config["umo_whitelist"] = [scope]
        config["summary_prompt"] = (
            DEFAULT_SUMMARY_PROMPT
            + "\n本次只整理星桥项目的迁移与验收状态，必须保留责任人的稳定 ID。"
        )
        await manager.sync(scope)
        revised = await client.request(
            "GET", manager.path(scope), params={"detail": "content"}
        )
        assert (
            revised["source_query"] == config["summary_prompt"]
            and not revised["content"]
        )
        assert revised["trigger"]["refresh_cron"] == "0 */12 * * *"
        await manager.refresh(scope)
        await wait_operations()
        refreshed = await manager.read(scope, fresh=True)
        assert (
            "验收" in refreshed["content"]
            and "participant:summary-test:101" in refreshed["content"]
        )
        assert (await client.stats(bank))["total_nodes"] == nodes
        # Accelerate only this disposable model's server schedule. No plugin
        # tick or manual refresh runs while waiting for Hindsight's cron worker.
        await capture(
            "101",
            "小林",
            "更新星桥项目状态：部署验收已由我完成，结论通过。",
            "已记录你报告星桥部署验收通过。",
        )
        await wait_operations()
        await client.request(
            "PATCH",
            manager.path(scope),
            {"trigger": {**refreshed["trigger"], "refresh_cron": "* * * * *"}},
        )
        async with asyncio.timeout(480):
            while True:
                scheduled = await manager.read(scope, fresh=True)
                if (
                    scheduled
                    and scheduled.get("content")
                    and scheduled.get("last_refreshed_at")
                    != refreshed.get("last_refreshed_at")
                ):
                    break
                await asyncio.sleep(3)
        scheduled_op = await manager.latest_operation(scope)
        assert scheduled_op["status"] == "completed"
        # Cross the default 300-second discovery tick: unchanged memories must not spend a new
        # generation. Read-only probes don't update the source watermark.
        for _ in range(110):
            await asyncio.sleep(3)
            assert (await manager.latest_operation(scope))["id"] == scheduled_op["id"]
        await manager.sync(scope)
        await client.request("DELETE", f"/v1/default/banks/{bank}/memories")
        assert await manager.read(scope, fresh=True) is None
        await manager.sync(scope)
        cleared = await client.request(
            "GET", manager.path(scope), params={"detail": "content"}
        )
        assert not cleared["content"]
    finally:
        try:
            if created:
                await client.request("DELETE", f"/v1/default/banks/{bank}")
        finally:
            await client.close()
