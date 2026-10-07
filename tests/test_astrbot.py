"""Run the adapter against real AstrBot request, tool and history types."""

import asyncio
import json
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

pytestmark = pytest.mark.astrbot


class Config(dict):
    async def save_config_async(self):
        self.saved = True


class Event:
    def __init__(self, umo="allowed", message_id="message-1", admin=True):
        self.unified_msg_origin = umo
        self.message_obj = SimpleNamespace(message_id=message_id)
        self.extra = {}
        self.admin = admin

    def set_extra(self, key, value):
        self.extra[key] = value

    def get_extra(self, key, default=None):
        return self.extra.get(key, default)

    def is_stopped(self):
        return False

    def is_admin(self):
        return self.admin

    def plain_result(self, text):
        return text


@pytest_asyncio.fixture
async def plugin(adapter, tmp_path, monkeypatch):
    monkeypatch.setattr(
        adapter.StarTools, "get_data_dir", lambda _: tmp_path / "plugin"
    )
    instance = adapter.HindsightConnector(
        SimpleNamespace(), Config(umo_whitelist=["allowed"])
    )
    await instance.initialize()
    instance.task.cancel()
    with suppress(asyncio.CancelledError):
        await instance.task
    instance.client = SimpleNamespace(
        recall=AsyncMock(return_value=[{"text": "Prefers Python"}]), close=AsyncMock()
    )
    yield instance
    await instance.terminate()


async def test_request_local_tool_and_temporary_recall(adapter, plugin):
    from astrbot.core.agent.message import Message, dump_messages_with_checkpoints

    tools = adapter.ToolSet()
    event = Event()
    req = adapter.ProviderRequest(
        prompt="What language?",
        system_prompt="Stable system",
        contexts=[{"role": "user", "content": "old context"}],
        func_tool=tools,
    )
    before = json.dumps(req.contexts)
    await plugin.prepare_request(event, req)
    assert req.system_prompt == "Stable system" and json.dumps(req.contexts) == before
    assert tools.tools == []
    tool = req.func_tool.get_tool("remember_current_context")
    assert tool.parameters == {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    memory = req.extra_user_content_parts[0]
    assert memory._no_save and "Prefers Python" in memory.text
    dumped = dump_messages_with_checkpoints(
        [
            Message(
                role="user", content=[adapter.TextPart(text="What language?"), memory]
            )
        ]
    )
    assert "hindsight_memory" not in json.dumps(dumped)
    await plugin.prepare_request(event, req)
    assert plugin.client.recall.await_count == 1
    assert len(req.extra_user_content_parts) == 1


async def test_no_scope_no_network_no_tool_no_capture(adapter, plugin):
    event = Event("allowed:another-user")
    req = adapter.ProviderRequest(prompt="Private message")
    await plugin.prepare_request(event, req)
    assert not plugin.client.recall.called
    assert req.func_tool is None and req.extra_user_content_parts == []
    assert event.extra == {}


async def test_real_tool_executor_marks_flush_and_final_response_is_retained(
    adapter, plugin
):
    from astrbot.core.agent.message import Message
    from astrbot.core.agent.run_context import ContextWrapper
    from astrbot.core.astr_agent_tool_exec import FunctionToolExecutor

    event = Event()
    req = adapter.ProviderRequest(
        prompt="Remember I prefer Python",
        extra_user_content_parts=[adapter.TextPart(text="Alice: use type annotations")],
    )
    await plugin.prepare_request(event, req)
    tool = req.func_tool.get_tool("remember_current_context")
    run = ContextWrapper(
        context=SimpleNamespace(event=event),
        messages=[
            Message(
                role="user",
                content=[
                    adapter.TextPart(text=req.prompt),
                    *req.extra_user_content_parts,
                ],
            )
        ],
    )
    result = [value async for value in FunctionToolExecutor.execute(tool, run)]
    assert result and "Scheduled" in str(result)
    assert event.get_extra(adapter.EVENT_KEY).force
    assert (await plugin.store.status("allowed"))["rounds"] == 0
    run.messages.extend(
        [
            Message(role="tool", content="HUGE TOOL RESULT", tool_call_id="call-1"),
            Message(
                role="assistant", content=[adapter.TextPart(text="I will use Python.")]
            ),
        ]
    )
    resp = adapter.LLMResponse(role="assistant", completion_text="I will use Python.")
    await plugin.finish_turn(event, run, resp)
    assert not plugin.active_umos()
    await plugin.worker.tick()
    job = (await plugin.store.due_jobs(float("inf")))[0]
    content = json.loads(job["payload"])["items"][0]["content"]
    assert "I will use Python." in content and "Alice: use type annotations" in content
    assert "HUGE TOOL RESULT" not in content and "hindsight_memory" not in content
    await plugin.finish_turn(event, run, resp)
    assert len(await plugin.store.due_jobs(float("inf"))) == 1


async def test_recall_timeout_keeps_chat_and_tool_available(adapter, plugin):
    async def slow(*args):
        await asyncio.sleep(1)

    plugin.client.recall = slow
    plugin.config["recall_timeout_seconds"] = 0.01
    req = adapter.ProviderRequest(prompt="Hello")
    await plugin.prepare_request(Event(), req)
    assert not req.extra_user_content_parts
    assert req.func_tool.get_tool("remember_current_context")


async def test_failed_turn_not_stored_and_releases_idle_block(adapter, plugin):
    event = Event()
    await plugin.prepare_request(event, adapter.ProviderRequest(prompt="User message"))
    await plugin.finish_turn(
        event,
        SimpleNamespace(messages=[]),
        adapter.LLMResponse(role="err", completion_text="Failure"),
    )
    assert not plugin.active_umos()
    assert (await plugin.store.status("allowed"))["rounds"] == 0


async def test_admin_controls_current_scope_and_persists_whitelist(plugin):
    event = Event("new-scope")
    replies = [r async for r in plugin.memory_command(event, "enable")]
    assert replies and plugin.enabled("new-scope") and plugin.config.saved
    assert plugin.enabled("allowed")
    await anext(plugin.memory_command(event, "disable"))
    assert not plugin.enabled("new-scope")
    assert plugin.enabled("allowed")
    outsider = Event("outsider", admin=False)
    await anext(plugin.memory_command(outsider, "enable"))
    assert not plugin.enabled("outsider")


def test_standard_metadata_and_plugin_registration(adapter):
    from pathlib import Path

    import yaml
    from astrbot.core.star.star import star_map

    root = Path(adapter.__file__).parent
    metadata = yaml.safe_load((root / "metadata.yaml").read_text())
    schema = json.loads((root / "_conf_schema.json").read_text())
    assert metadata["name"] == "astrbot_plugin_hindsight_connector"
    assert star_map[adapter.__name__].star_cls_type is adapter.HindsightConnector
    assert schema["api_key"]["secret"] is True
    assert schema["umo_whitelist"]["default"] == []
    assert schema["batch_rounds"]["default"] == 15
    assert schema["idle_minutes"]["default"] == 30
    assert schema["batch_chars"]["default"] == 6000


async def test_cache_prefix_stays_intact_and_recall_follows_media(adapter, plugin):
    from copy import deepcopy

    from astrbot.core.agent.message import Message, dump_messages_with_checkpoints

    old_history = [
        {"role": "user", "content": "Earlier request\n" * 500},
        {"role": "assistant", "content": "Earlier result\n" * 500},
    ]
    before = deepcopy(old_history)
    event = Event()
    req = adapter.ProviderRequest(
        prompt="Current question", system_prompt="Stable system", contexts=old_history
    )
    await plugin.prepare_request(event, req)
    schema = req.func_tool.get_tool("remember_current_context").parameters.copy()
    current = await req.assemble_context()
    # AstrBot appends media after extra_user_content_parts during assembly.
    current["content"].append(
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    )
    messages = [Message.model_validate(item) for item in old_history] + [
        Message.model_validate(current)
    ]
    run = SimpleNamespace(messages=messages)
    await plugin.place_recall_last(event, run)
    assert run.messages[-1].content[-1].text.startswith("<hindsight_memory>")
    assert run.messages[-1].content[-2].type == "image_url"
    before_save = [part.model_dump() for part in run.messages[-1].content]
    saved = dump_messages_with_checkpoints(run.messages)
    # Only the new trailing recall is removed. Every older message and every
    # content part before that boundary retain their exact model representation.
    assert saved[:-1] == [message.model_dump() for message in run.messages[:-1]]
    assert saved[-1]["content"] == before_save[:-1]
    assert req.contexts == before and req.system_prompt == "Stable system"
    next_event = Event(message_id="message-2")
    next_req = adapter.ProviderRequest(
        prompt="Next question", contexts=saved, system_prompt=req.system_prompt
    )
    next_before = deepcopy(next_req.contexts)
    plugin.client.recall.return_value = [{"text": "Different current recall"}]
    await plugin.prepare_request(next_event, next_req)
    assert next_req.contexts == next_before
    assert next_req.func_tool.get_tool("remember_current_context").parameters == schema
    assert "Prefers Python" not in json.dumps(next_req.contexts)
