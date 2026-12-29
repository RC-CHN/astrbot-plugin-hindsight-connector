"""Keep queries grounded and complete memory statements within their budget."""

import pytest

from connector.recall import pack_memories, recall_query


def test_follow_up_uses_visible_roles_and_preserves_group_subjects():
    source = {
        "chat_type": "group",
        "participant_id": "participant:chat:17",
        "sender_name": "Sam",
    }
    query = recall_query(
        "那他呢？",
        [
            {"role": "system", "content": "SYSTEM SECRET"},
            {"role": "user", "content": "Alex (participant:chat:28) 的项目叫星河。"},
            {"role": "assistant", "content": "星河正在测试。"},
            {"role": "tool", "content": "TOOL SECRET"},
            {"role": "assistant", "content": "INTERMEDIATE", "tool_calls": [{}]},
        ],
        [{"type": "text", "text": "INJECTED MEMORY", "_no_save": True}],
        source,
    )
    assert "participant:chat:17" in query and "participant:chat:28" in query
    assert "Previous user" in query and "Previous assistant" in query
    assert "SYSTEM SECRET" not in query and "TOOL SECRET" not in query
    assert "INTERMEDIATE" not in query and "INJECTED MEMORY" not in query
    assert "speakers remain independent" in query


def test_standalone_query_ignores_unrelated_history_and_unwraps_template():
    original = "Remember: I prefer Python for the new project."
    query = recall_query(
        "<prompt>" + original + "</prompt>",
        [{"role": "user", "content": "Old unrelated topic"}],
        [],
        {},
        "<prompt>{{prompt}}</prompt>",
    )
    assert query == original


@pytest.mark.parametrize("prompt", ["那他呢？", "这" * 1000, "What about it?", ""])
def test_query_byte_budget_with_unicode_and_large_history(prompt):
    query = recall_query(prompt, [{"role": "user", "content": "中" * 4000}], [], {})
    assert len(query.encode()) <= 1200
    if prompt:
        assert query.startswith(prompt[:20])
    else:
        assert not query


def test_whole_item_budget_skips_oversize_and_keeps_complete_later_fact():
    complete = "Sam (participant:chat:17) 已完成星河测试，并非仍待完成。"
    body, count, omitted = pack_memories(
        [{"text": "Oversized " * 1000}, {"text": complete}, {"text": complete}],
        "Saved summary",
        limit=100,
    )
    assert complete in body and "Oversized" not in body
    assert body.endswith("Saved summary") and len(body) <= 100
    assert count == omitted == 1


def test_provenance_keeps_types_dates_and_subject_without_inventing_dates():
    body, count, _ = pack_memories(
        [
            {
                "text": "Task was completed.",
                "type": "observation",
                "mentioned_at": "2026-10-09T12:00:00Z",
                "metadata": {
                    "participant_id": "participant:chat:17",
                    "api_key": "PRIVATE",
                },
            },
            {"text": "A stable preference.", "type": "world"},
        ]
    )
    assert count == 2 and "observation" in body
    assert "2026-10-09T12:00:00Z" in body and "participant:chat:17" in body
    assert "PRIVATE" not in body and "occurred_start" not in body


def test_top_k_and_malformed_results_do_not_consume_valid_slots():
    body, count, _ = pack_memories(
        [
            None,
            {},
            {"text": 9},
            {"text": "a"},
            {"text": "a"},
            {"text": "b"},
            {"text": "c"},
        ],
        top_k=2,
    )
    assert body == "a\n\nb" and count == 2


def test_identical_statements_from_different_people_keep_exact_subject_ids():
    long_id = "participant:" + "x" * 180
    body, count, _ = pack_memories(
        [
            {"text": "Prefers coffee.", "metadata": {"participant_id": long_id}},
            {
                "text": "Prefers coffee.",
                "metadata": {"participant_id": "participant:chat:28"},
            },
            {"text": "Prefers coffee.", "metadata": {"participant_id": long_id}},
        ]
    )
    assert count == 2 and long_id in body and "participant:chat:28" in body
