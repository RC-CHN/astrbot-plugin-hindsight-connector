"""Test fixtures with isolated state and optional real AstrBot imports."""

import importlib
import importlib.util
import os
import sys
import uuid
from pathlib import Path

import pytest
import pytest_asyncio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from connector.store import MemoryStore  # noqa: E402


@pytest_asyncio.fixture
async def store(tmp_path):
    memory = MemoryStore(tmp_path / "state" / "memory.sqlite3")
    await memory.open()
    yield memory
    await memory.close()


@pytest.fixture(scope="session")
def adapter(tmp_path_factory):
    source = os.environ.get("ASTRBOT_SOURCE")
    if source:
        sys.path.insert(0, source)
    if importlib.util.find_spec("astrbot") is None:
        pytest.skip("Set ASTRBOT_SOURCE to run compatibility tests against AstrBot")
    os.environ["ASTRBOT_ROOT"] = str(tmp_path_factory.mktemp("astrbot"))
    name = "astrbot_plugin_hindsight_connector"
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    spec.loader.exec_module(package)
    return importlib.import_module(name + ".main")


@pytest.fixture
def astrbot_group_request(adapter):
    """Build synthetic requests using AstrBot's actual group-context producers."""
    from types import SimpleNamespace

    from astrbot.builtin_stars.astrbot.group_chat_context import GroupChatContext
    from astrbot.core.agent_input import append_system_reminders
    from astrbot.core.agent_media import append_quoted_content
    from astrbot.core.message.components import Plain, Reply
    from astrbot.core.platform.astr_message_event import AstrMessageEvent
    from astrbot.core.platform.astrbot_message import (
        AstrBotMessage,
        Group,
        MessageMember,
    )
    from astrbot.core.platform.message_type import MessageType
    from astrbot.core.platform.platform_metadata import PlatformMetadata

    async def build(scope, account, nickname, text, *, history=(), quote=None):
        platform, _, room = scope.split(":", 2)

        def event_for(account, nickname, text):
            message = AstrBotMessage()
            message.type = MessageType.GROUP_MESSAGE
            message.sender = MessageMember(user_id=account, nickname=nickname)
            message.group = Group(group_id=room, group_name="Fictional testing group")
            message.self_id = "fictional-assistant"
            message.session_id = room
            message.message_id = uuid.uuid4().hex
            message.message = [Plain(text)]
            message.message_str = text
            message.raw_message = {}
            return AstrMessageEvent(
                text,
                message,
                PlatformMetadata(
                    name="aiocqhttp",
                    description="Fictional testing adapter",
                    id=platform,
                ),
                room,
            )

        group = GroupChatContext(
            None,
            SimpleNamespace(
                get_config=lambda **_: {
                    "provider_settings": {"image_caption_prompt": ""},
                    "provider_ltm_settings": {
                        "image_caption": False,
                        "active_reply": {
                            "method": "possibility_reply",
                            "possibility_reply": 0,
                        },
                    },
                }
            ),
        )
        for prior_account, prior_name, prior_text in history:
            await group.handle_message(event_for(prior_account, prior_name, prior_text))
        event = event_for(account, nickname, text)
        if quote:
            quote_id, quote_name, quote_text = quote
            event.message_obj.message.insert(
                0,
                Reply(
                    id="fictional-quote",
                    sender_id=quote_id,
                    sender_nickname=quote_name,
                    message_str=quote_text,
                    chain=[Plain(quote_text)],
                ),
            )
        await group.handle_message(event)
        req = adapter.ProviderRequest(prompt=text, system_prompt="Stable system prompt")
        await append_quoted_content(event, req, "", SimpleNamespace())
        append_system_reminders(
            event,
            req,
            {
                "identifier": True,
                "datetime_system_prompt": True,
                "group_name_display": True,
            },
            "Asia/Shanghai",
        )
        await group.on_req_llm(event, req)
        return event, req

    return build
