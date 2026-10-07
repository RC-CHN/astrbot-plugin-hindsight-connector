"""Verify the boundary between conversation material and agent internals."""

from connector.material import collect_material, compact_text, text_parts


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
    assert raw < 200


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
