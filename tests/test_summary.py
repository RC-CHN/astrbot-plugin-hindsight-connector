"""Exercise summary lifecycle, restart recovery and read-only chat use."""

import asyncio
import json
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from connector.client import HindsightClient, HindsightError
from connector.summary import (
    DEFAULT_SUMMARY_PROMPT,
    MODEL_ID,
    V031_SUMMARY_PROMPT,
    SummaryManager,
    summary_excerpt,
    summary_settings,
)


@pytest_asyncio.fixture
async def summary_service(store):
    class Service:
        config = {"summary_enabled": True, "umo_whitelist": ["group", "private"]}
        models = {}
        requests = []
        operations = {}
        nodes = {}
        fail = False
        lose_create_ack = False
        lose_refresh_ack = False
        refresh_count = 0

        def respond(self, request):
            path = request.url.path
            bank = path.split("/")[4]
            self.requests.append(
                (
                    request.method,
                    path,
                    json.loads(request.content) if request.content else None,
                )
            )
            if self.fail:
                return httpx.Response(503, json={"secret": "not-for-chat"})
            if path.endswith("/stats"):
                return httpx.Response(
                    200, json={"total_nodes": self.nodes.get(bank, 2)}
                )
            if path.endswith("/operations"):
                status = request.url.params.get("status")
                return httpx.Response(
                    200,
                    json={
                        "operations": [
                            op
                            for op in self.operations.get(bank, [])
                            if not status or op["status"] == status
                        ]
                    },
                )
            if path.endswith("/mental-models") and request.method == "POST":
                assert bank not in self.models
                body = json.loads(request.content)
                self.models[bank] = {
                    **body,
                    "bank_id": bank,
                    "content": "",
                    "is_stale": True,
                }
                self.operations[bank] = [
                    {
                        "id": "first-refresh",
                        "mental_model_id": MODEL_ID,
                        "status": "pending",
                    }
                ]
                if self.lose_create_ack:
                    self.lose_create_ack = False
                    raise httpx.ReadTimeout("secret response", request=request)
                return httpx.Response(
                    200,
                    json={"mental_model_id": MODEL_ID, "operation_id": "first-refresh"},
                )
            if bank not in self.models:
                return httpx.Response(404)
            model = self.models[bank]
            if request.method == "PATCH":
                model.update(json.loads(request.content))
            if path.endswith("/clear"):
                model.update(content="", last_refreshed_at=None, is_stale=True)
            if path.endswith("/refresh"):
                self.refresh_count += 1
                operation_id = (
                    "explicit-refresh"
                    if self.refresh_count == 1
                    else f"explicit-refresh-{self.refresh_count}"
                )
                self.operations[bank] = [
                    {
                        "id": operation_id,
                        "mental_model_id": MODEL_ID,
                        "status": "pending",
                    }
                ]
                if self.lose_refresh_ack:
                    self.lose_refresh_ack = False
                    raise httpx.ReadTimeout("private response", request=request)
                return httpx.Response(
                    200, json={"operation_id": operation_id, "status": "pending"}
                )
            return httpx.Response(200, json=deepcopy(model))

        def complete(self, umo="group", **updates):
            bank = store.bank_id(umo)
            self.operations[bank][0]["status"] = "completed"
            self.models[bank].update(
                content="有明确归属的长期摘要",
                is_stale=False,
                last_refreshed_at="2026-10-08T00:00:00Z",
                **updates,
            )

    service = Service()
    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(service.respond)
    )

    def enabled(umo):
        return umo in service.config["umo_whitelist"]

    manager = SummaryManager(store, client, service.config, enabled)
    service.manager, service.client, service.store = manager, client, store
    yield service
    await client.close()


def test_editable_preset_and_interval_defaults():
    preset = summary_settings({})
    assert preset["source_query"] == DEFAULT_SUMMARY_PROMPT
    assert preset["trigger"]["refresh_cron"] == "0 */12 * * *"
    assert preset["trigger"]["budget"] == "low"
    assert preset["trigger"]["exclude_mental_models"]
    assert preset["tags"] == []
    assert summary_settings({"summary_prompt": " \n"}) == preset
    assert summary_settings({"summary_prompt": V031_SUMMARY_PROMPT}) == preset
    edited = V031_SUMMARY_PROMPT + "\n只关注项目进展。"
    assert summary_settings({"summary_prompt": edited})["source_query"] == edited
    assert (
        summary_settings({"summary_prompt": "我的自定义规则"})["source_query"]
        == "我的自定义规则"
    )
    assert summary_settings({"summary_refresh_hours": 7}) == preset
    assert (
        summary_settings({"summary_refresh_hours": 24})["trigger"]["refresh_cron"]
        == "0 0 * * *"
    )
    assert summary_settings({"summary_max_tokens": 99999})["max_tokens"] == 4096
    schema = json.loads((Path(__file__).parents[1] / "_conf_schema.json").read_text())
    assert schema["summary_prompt"]["default"] == DEFAULT_SUMMARY_PROMPT
    assert schema["summary_refresh_hours"]["default"] == 12


async def test_creation_idempotent_scoped_and_empty_bank_waits(summary_service):
    s = summary_service
    s.nodes[s.store.bank_id("private")] = 0
    await s.manager.tick()
    await s.manager.tick()
    assert list(s.models) == [s.store.bank_id("group")]
    assert len([r for r in s.requests if r[0] == "POST"]) == 1
    assert await s.manager.registered() == {"group"}
    s.nodes[s.store.bank_id("private")] = 1
    await s.manager.tick()
    assert len(s.models) == 2
    assert all(m["id"] == MODEL_ID for m in s.models.values())


async def test_missing_switch_does_no_background_requests(summary_service):
    s = summary_service
    del s.config["summary_enabled"]
    await s.manager.tick()
    assert s.requests == []
    assert await s.manager.read("group") is None
    with pytest.raises(ValueError):
        await s.manager.refresh("group")
    assert s.requests == []


async def test_disable_across_restart_pauses_remote_and_resume_keeps_content(
    summary_service,
):
    s = summary_service
    await s.manager.sync("group")
    s.complete()
    s.config["umo_whitelist"].remove("group")
    restarted = SummaryManager(s.store, s.client, s.config, s.manager.enabled)
    await restarted.tick()
    model = s.models[s.store.bank_id("group")]
    assert model["trigger"]["refresh_cron"] is None
    assert model["content"]
    assert "group" not in await restarted.registered()
    before = len(s.requests)
    assert await restarted.read("group", fresh=True) is None
    assert len(s.requests) == before
    s.config["umo_whitelist"].append("group")
    await restarted.sync("group")
    assert model["trigger"]["refresh_cron"] == "0 */12 * * *"
    assert model["content"]
    assert not any(r[1].endswith("/refresh") for r in s.requests)


async def test_feature_off_and_pause_failure_remain_retryable(summary_service):
    s = summary_service
    await s.manager.tick()
    s.config["summary_enabled"] = False
    s.fail = True
    await s.manager.tick()
    assert await s.manager.registered() == {"group", "private"}
    assert all(
        "503" in value and "secret" not in value for value in s.manager.errors.values()
    )
    s.fail = False
    await s.manager.tick()
    assert not await s.manager.registered()
    assert all(m["trigger"]["refresh_cron"] is None for m in s.models.values())


async def test_lost_creation_ack_never_duplicates_model_and_still_can_pause(
    summary_service,
):
    s = summary_service
    s.lose_create_ack = True
    with pytest.raises(HindsightError):
        await s.manager.sync("group")
    await s.manager.sync("group")
    assert len([r for r in s.requests if r[0] == "POST"]) == 1
    s.config["summary_enabled"] = False
    await s.manager.tick()
    assert s.models[s.store.bank_id("group")]["trigger"]["refresh_cron"] is None


async def test_prompt_edit_waits_for_old_job_then_rebuilds_once(
    summary_service,
):
    s = summary_service
    await s.manager.sync("group")
    model = s.models[s.store.bank_id("group")]
    s.config["summary_prompt"] = "新规则，保留每个人的稳定 ID"
    await s.manager.sync("group")
    assert model["source_query"] == DEFAULT_SUMMARY_PROMPT
    assert model["trigger"]["refresh_cron"] is None
    assert not any(r[1].endswith("/clear") for r in s.requests)
    s.complete()
    s.requests.clear()
    await s.manager.sync("group")
    assert (
        model["source_query"] == s.config["summary_prompt"] and model["content"] == ""
    )
    assert model["trigger"]["refresh_cron"] == "0 */12 * * *"
    writes = [r for r in s.requests if r[0] != "GET"]
    assert writes[0][1].endswith("/clear") and writes[1][0] == "PATCH"
    assert sum(r[1].endswith("/refresh") for r in s.requests) == 1
    s.complete()
    s.config["summary_prompt"] = ""
    await s.manager.sync("group")
    assert model["source_query"] == DEFAULT_SUMMARY_PROMPT and not model["content"]


async def test_read_and_cache_never_generate_and_disabled_session_cannot_read(
    summary_service,
):
    s = summary_service
    await s.manager.sync("group")
    s.complete()
    s.requests.clear()
    assert (await s.manager.read("group"))["content"]
    assert (await s.manager.read("group"))["content"]
    assert len(s.requests) == 2 and all(r[0] == "GET" for r in s.requests)
    assert await s.manager.read("other") is None
    assert len(s.requests) == 2
    assert all(s.store.bank_id("group") in r[1] for r in s.requests)


async def test_empty_bank_stops_summary_read_and_clears_saved_content(summary_service):
    s = summary_service
    await s.manager.sync("group")
    s.complete()
    s.nodes[s.store.bank_id("group")] = 0
    assert await s.manager.read("group", fresh=True) is None
    await s.manager.sync("group")
    assert s.models[s.store.bank_id("group")]["content"] == ""


async def test_failed_refresh_is_never_automatically_restarted(summary_service):
    s = summary_service
    await s.manager.sync("group")
    s.complete(last_refresh_failed_at="2026-10-08T01:00:00Z")
    s.operations[s.store.bank_id("group")][0]["status"] = "failed"
    s.requests.clear()
    await s.manager.sync("group")
    assert all(r[0] == "GET" for r in s.requests)
    results = await asyncio.gather(
        s.manager.refresh("group"), s.manager.refresh("group")
    )
    assert (
        results[0]["operation_id"] == results[1]["operation_id"] == "explicit-refresh"
    )
    assert len([r for r in s.requests if r[1].endswith("/refresh")]) == 1


def test_summary_excerpt_bounds_and_freshness_are_explicit():
    model = {
        "content": "状态" * 4000 + "尚未验收",
        "last_refreshed_at": "2026-10-08T00:00:00Z",
        "is_stale": True,
        "last_refresh_failed_at": "failed",
    }
    assert summary_excerpt(model) == ""
    heading = summary_excerpt({**model, "content": "x"}).removesuffix("x")
    assert summary_excerpt({**model, "content": "x"}, len(heading)) == ""
    complete = "进" * (1200 - len(heading) - 4) + "尚未验收"
    model["content"] += "\n" + complete + "\n另一项已取消"
    text = summary_excerpt(model)
    assert text == heading + complete
    assert len(text) == 1200
    assert "derived historical data" in text and "newer memories exist" in text
    assert "last refresh failed" in text
    assert summary_excerpt(None) == summary_excerpt({"content": ""}) == ""


async def test_saved_default_rebuilds_once_after_upgrade(summary_service):
    s = summary_service
    await s.manager.sync("group")
    s.complete(source_query=V031_SUMMARY_PROMPT)
    s.config["summary_prompt"] = V031_SUMMARY_PROMPT
    await s.manager.sync("group")
    model = s.models[s.store.bank_id("group")]
    assert model["source_query"] == DEFAULT_SUMMARY_PROMPT and not model["content"]
    s.complete()
    await s.manager.sync("group")
    assert s.refresh_count == 1
    assert sum(path.endswith("/clear") for _, path, _ in s.requests) == 1


async def test_group_preset_checks_all_ids_without_rewriting_admin_content(
    summary_service,
):
    s = summary_service
    scope = "demo:GroupMessage:room"
    s.config["umo_whitelist"].append(scope)
    await s.manager.sync(scope)
    s.complete(
        scope,
        reflect_response={
            "based_on": {
                "world": [{"text": "participant:demo:170 原始发言"}],
                "experience": [{"text": "participant:demo:bot%2F1 自报"}],
                "observation": [{"text": "participant:demo:50 明确同意"}],
            }
        },
    )
    model = s.models[s.store.bank_id(scope)]
    personal = "【participant:demo:170】小林偏好简短答复。"
    report = "【participant:demo:bot%2F1】自报已通知 participant:demo:50，待确认。"
    project = "【会话】项目尚未验收。"
    raw = "\n".join(
        [
            personal,
            personal,
            "- " + report,
            "【participant:demo:17】缩短的标识。",
            "【demo:170】缺少前缀。",
            "【participant:demo:50】代 participant:demo:99 报名。",
            "【participant:demo:50】通知 participant:demo: 后待确认。",
            "【会话】participant:demo:170 的个人偏好。",
            "没有归属的个人信息。",
            project,
        ]
    )
    model["content"] = raw
    result = await s.manager.read(scope, fresh=True)
    assert result["content"] == raw and "reflect_response" not in result
    assert "原始发言" not in str(result)
    assert summary_excerpt(result).splitlines()[1:] == [personal, report, project]
    del model["reflect_response"]
    result = await s.manager.read(scope, fresh=True)
    assert summary_excerpt(result).splitlines()[1:] == [project]
    model.update(source_query="自定义格式", content="自定义正文")
    assert summary_excerpt(await s.manager.read(scope, fresh=True)).endswith(
        "自定义正文"
    )


async def test_prompt_rebuild_lost_ack_and_terminal_failure_are_not_resubmitted(
    summary_service,
):
    s = summary_service
    await s.manager.sync("group")
    s.complete()
    s.config["summary_prompt"] = "新提示词"
    s.lose_refresh_ack = True
    with pytest.raises(HindsightError):
        await s.manager.sync("group")
    assert s.refresh_count == 1
    s.operations[s.store.bank_id("group")][0]["status"] = "failed"
    restarted = SummaryManager(s.store, s.client, s.config, s.manager.enabled)
    await restarted.sync("group")
    await restarted.sync("group")
    assert s.refresh_count == 1
    async with s.store.lock:
        row = await (
            await s.store.db.execute("SELECT COUNT(*) FROM summary_rebuilds")
        ).fetchone()
        assert row[0] == 0


async def test_full_summary_read_discards_reflect_evidence(summary_service):
    s = summary_service
    await s.manager.sync("group")
    s.complete()
    s.models[s.store.bank_id("group")]["reflect_response"] = {
        "based_on": {"facts": ["Do not inject raw evidence"]}
    }
    model = await s.manager.read("group", fresh=True)
    assert model["is_stale"] is False and "reflect_response" not in model


async def test_missing_stats_never_clears_saved_summary(summary_service):
    s = summary_service
    await s.manager.sync("group")
    s.complete()
    bank = s.store.bank_id("group")
    s.requests.clear()

    orig_stats = s.client.stats

    async def empty_stats(_bank):
        return {}

    s.client.stats = empty_stats
    try:
        with pytest.raises(HindsightError):
            await s.manager.sync("group")
        assert s.models[bank]["content"]
        assert not any(path.endswith("/clear") for _, path, _ in s.requests)
    finally:
        s.client.stats = orig_stats


async def test_group_summary_blocks_mixed_case_participant_mentions(summary_service):
    s = summary_service
    scope = "demo:GroupMessage:room"
    s.config["umo_whitelist"].append(scope)
    await s.manager.sync(scope)
    s.complete(
        scope,
        reflect_response={
            "based_on": {"world": [{"text": "participant:demo:170 原始发言"}]}
        },
    )
    model = s.models[s.store.bank_id(scope)]
    model["content"] = "\n".join(
        [
            "【会话】Participant:demo:999 的私事。",
            "【participant:demo:170】提及 Participant:demo:999。",
            "【会话】项目正常推进。",
        ]
    )
    result = await s.manager.read(scope, fresh=True)
    assert summary_excerpt(result).splitlines()[1:] == ["【会话】项目正常推进。"]


async def test_failing_removed_sessions_do_not_starve_active_sync(summary_service):
    s = summary_service
    for i in range(22):
        await s.manager._register(f"removed-{i}", True)
    s.config["umo_whitelist"] = ["active-session"]
    orig_sync = s.manager.sync
    synced = []

    async def tracked_sync(umo):
        synced.append(umo)
        if umo.startswith("removed-"):
            raise HindsightError(503)
        return await orig_sync(umo)

    s.manager.sync = tracked_sync
    await s.manager.tick()
    assert "active-session" in synced
