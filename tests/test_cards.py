"""Verify bounded local layouts for CJK, long words and untrusted plain text."""

from PIL import Image, ImageFont

from connector.cards import Card, display_time, render_card, wrap_text


def test_wrap_handles_cjk_newlines_and_long_identifiers():
    font = ImageFont.load_default(size=24)
    for text in [
        "LongIdentifier" * 1000,
        "中文换行测试\n" * 1000,
        "<script>alert(1)</script>" * 100,
    ]:
        lines = wrap_text(text, font, 240, 4)
        assert len(lines) <= 4
        assert all(font.getlength(line) <= 240 for line in lines)


def test_wrap_keeps_a_command_together_at_the_end_of_a_line():
    font = ImageFont.load_default(size=24)
    command = "/hmem check --text"
    width = round(font.getlength(command)) + 2
    assert wrap_text(f"Retry with {command}", font, width, 2) == ["Retry with", command]


def test_card_render_and_plain_text_share_data(tmp_path):
    def font(size, bold=False):
        return ImageFont.load_default(size=size)

    card = Card(
        "Memory status",
        badge="Enabled",
        metrics=[{"label": "Rounds", "value": "8 / 15", "progress": 8 / 15}],
        sections=[
            {
                "title": "Memory",
                "meta": "10-08 10:00",
                "tag": "Fact",
                "text": "hello " * 100,
            }
        ],
        footer="/hmem help",
    )
    path = tmp_path / "card.png"
    render_card(card, path, font)
    with Image.open(path) as image:
        assert image.width == 960 and image.height < 1800
        assert image.getbbox()
    assert "Rounds：8 / 15" in card.text()
    assert "/hmem help" in card.text()


def test_display_time_handles_missing_or_invalid_values():
    assert display_time(None) == "时间未知"
    assert display_time(False) == "时间未知"
    assert display_time(True) == "时间未知"
    assert display_time("not a timestamp") == "时间未知"
    assert "10-08" in display_time("2026-10-08T10:00:00Z")
