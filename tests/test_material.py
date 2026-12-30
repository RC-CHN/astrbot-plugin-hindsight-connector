"""Verify the boundary between conversation material and agent internals."""

import pytest

from connector.material import collect_material, compact_text, text_parts, unwrap_prompt


@pytest.mark.parametrize(
    "template",
    [
        "",
        "{{prompt}}",
        "Follow these rules: ",
        "<rules>Be concise.</rules>{{prompt}}<suffix>End</suffix>",
        "First:{{prompt}}\nRepeat:{{prompt}}",
    ],
)
def test_exact_configured_template_is_reversible_without_tag_specific_rules(template):
    original = "Literal <sys_instruct>user-authored example</sys_instruct>\nUse Python."
    prepared = (
        template.replace("{{prompt}}", original)
        if "{{prompt}}" in template
        else template + original
    )
    assert unwrap_prompt(prepared, template) == original
    if template and template != "{{prompt}}":
        assert (
            unwrap_prompt("Unknown wrapper" + prepared, template)
            == "Unknown wrapper" + prepared
        )


def test_template_cleaning_requires_original_prompt_to_be_model_visible():
    template = "Always respond politely. {{prompt}}"
    prepared = template.replace("{{prompt}}", "I prefer Python")
    material, raw = collect_material(
        [("user", prepared)],
        [{"role": "user", "content": prepared}],
        "",
        "t",
        prompt_template=template,
    )
    assert material[0][0] == "turn:t:input:0"
    assert material[0][1].startswith("[Current user message; speaker=")
    assert material[0][1].endswith("\nI prefer Python")
    assert raw == len(material[0][1])
    missing, _ = collect_material(
        [("user", prepared)],
        [{"role": "user", "content": "Old history"}],
        "",
        "t",
        prompt_template=template,
    )
    assert missing == []


def test_excludes_tools_reasoning_recall_and_unseen_input():
    messages = [
        {"role": "system", "content": "SYSTEM_SECRET"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Use Python"},
                {"type": "text", "text": "GROUP_CONTEXT"},
                {"type": "text", "text": "<hindsight_memory>OLD_MEMORY"},
                {"type": "text", "text": "TEMP", "_no_save": True},
                {"type": "image_url", "image_url": "IMAGE_BYTES"},
            ],
        },
        {
            "role": "assistant",
            "content": "INTERMEDIATE",
            "tool_calls": [{"arguments": "FILE_BODY"}],
        },
        {"role": "tool", "content": "TOOL_OUTPUT" * 10000},
        {
            "role": "assistant",
            "content": [
                {"type": "think", "think": "REASONING"},
                {"type": "text", "text": "Implemented the requested change."},
            ],
        },
    ]
    result, raw = collect_material(
        [
            ("user", "Use Python"),
            ("context", "GROUP_CONTEXT"),
            ("context", "DROPPED_INPUT"),
        ],
        messages,
        "Implemented the requested change.",
        "turn-1",
    )
    payload = "\n".join(text for _, text in result)
    assert "Use Python" in payload and "GROUP_CONTEXT" in payload
    assert "Implemented the requested change." in payload
    for excluded in [
        "SYSTEM_SECRET",
        "OLD_MEMORY",
        "TEMP",
        "IMAGE_BYTES",
        "INTERMEDIATE",
        "FILE_BODY",
        "TOOL_OUTPUT",
        "REASONING",
        "DROPPED_INPUT",
    ]:
        assert excluded not in payload
    assert raw < 300


def test_large_code_and_lines_are_deterministically_folded():
    text = "Plan\n```python\n" + "file body\n" * 1000 + "```\nDone."
    assert compact_text(text, 6000) == "Plan\n[Code block omitted]\nDone."
    assert len(compact_text("日志" * 10000, 100)) <= 100
    assert len(compact_text("hello\n" * 10000, 6000)) == 6000


def test_no_history_import_or_unverified_answer():
    material, raw = collect_material(
        [("user", "was compressed away")],
        [
            {"role": "user", "content": "old history"},
            {"role": "assistant", "content": "old answer"},
        ],
        "final answer absent from runner",
        "turn-2",
    )
    assert material == [] and raw == 0
    assert text_parts([{"type": "think", "think": "private"}]) == []


def test_turn_size_is_bounded_even_with_many_context_blocks():
    candidates = [("context", f"{n}\n" + "some text\n" * 2000) for n in range(50)]
    messages = [{"role": "user", "content": text} for _, text in candidates]
    messages.append({"role": "assistant", "content": "Done"})
    material, raw = collect_material(candidates, messages, "Done", "t")
    assert sum(len(text) for _, text in material) <= 6000
    assert raw > 6000


def test_user_message_survives_many_contexts_and_identity_reminders_are_skipped():
    reminder = "<system_reminder>User ID: 1, Nickname: Sam\nCurrent datetime: 2026-12-30 10:00</system_reminder>"
    contexts = [
        ("context", f"Extra context block #{i} with details.") for i in range(25)
    ]
    candidates = [
        ("user", "Remember my peanut allergy."),
        ("context", reminder),
        *contexts,
    ]
    messages = [{"role": "user", "content": [text for _, text in candidates]}]
    messages[0]["content"] = [{"type": "text", "text": text} for _, text in candidates]
    messages.append({"role": "assistant", "content": "Noted."})
    material, _ = collect_material(
        candidates,
        messages,
        "Noted.",
        "turn-guard",
        source_metadata={"chat_type": "group", "participant_id": "participant:p:1"},
    )
    combined = "\n".join(text for _, text in material)
    assert "Remember my peanut allergy." in combined
    assert "Current datetime:" not in combined
