"""Local, bounded memory cards with a readable text fallback."""

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from math import ceil
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
LOGO = ROOT / "logo.png"
PORTRAITS = {
    name: ROOT / "views" / "memory" / "seio" / f"{name}.png"
    for name in ("ok", "notes", "reading", "error")
}
THEME = json.loads((ROOT / "templates" / "card.json").read_text(encoding="utf-8"))
_WARNING = re.compile(
    "失败|超时|异常|拒绝|不足|不存在|受限|无效|无法|重定向|繁忙|未配置"
)
# Keep a command with its verb, and closing punctuation with the preceding text.
_TOKEN = re.compile(
    r"\n|(?:/hmem(?: [a-z]+)?(?: --text)?|[a-zA-Z0-9_-]+|.)[，。！？、）；：」】]*"
)


def display_time(value) -> str:
    """Format API or local timestamps in the bot host's local time zone.

    Args:
        value: Epoch seconds or an ISO timestamp.

    Returns:
        A compact, readable timestamp, or a placeholder when unavailable.
    """
    if isinstance(value, bool):
        return "时间未知"
    try:
        moment = (
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            if isinstance(value, str)
            else datetime.fromtimestamp(value)
        )
        return moment.astimezone().strftime("%m-%d %H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return "时间未知"


@dataclass
class Card:
    """Shared content for image replies and copyable plain text."""

    title: str
    subtitle: str = ""
    badge: str = ""
    metrics: list[dict] = field(default_factory=list)
    sections: list[dict] = field(default_factory=list)
    footer: str = ""
    portrait: Literal["search", "ok", "notes", "reading", "error"] = "search"

    def text(self) -> str:
        """Return the same information without image rendering.

        Returns:
            A bounded, copyable text representation.
        """
        blocks = [
            self.title + (f" · {self.badge}" if self.badge else ""),
            self.subtitle,
        ]
        blocks.extend(f"{item['label']}：{item['value']}" for item in self.metrics)
        for section in self.sections:
            heading = " · ".join(
                str(section.get(key, ""))
                for key in ("title", "tag", "meta")
                if section.get(key)
            )
            body = section.get("text", "")
            if commands := section.get("commands"):
                body = "\n".join(f"{command}  {hint}" for command, hint in commands)
            blocks.append(heading + "\n" + body)
        blocks.append(self.footer)
        return "\n\n".join(block for block in blocks if block)


def wrap_text(text: str, font, width: int, max_lines: int) -> list[str]:
    """Wrap CJK, Latin and unbroken identifiers without overflowing the card.

    Args:
        text: Plain content, never interpreted as markup.
        font: Pillow font with Chinese coverage.
        width: Available horizontal pixels.
        max_lines: Maximum visible lines, with an ellipsis on truncation.

    Returns:
        Bounded lines ready for Pillow drawing.
    """
    lines, current = [], ""
    for match in _TOKEN.finditer(text[:12000].replace("\r", "").replace("\t", "  ")):
        word = match.group()
        split = len(word) > 1 and (len(word) > 128 or font.getlength(word) > width)
        for unit in word if split else (word,):
            if unit != "\n" and (
                not current or font.getlength(current + unit) <= width
            ):
                current += unit
                continue
            lines.append(current.rstrip())
            if len(lines) >= max_lines:
                last = lines[-1]
                while last and font.getlength(last + "…") > width:
                    last = last[:-1]
                lines[-1] = last + "…"
                return lines
            current = unit.lstrip()
    if current or not lines:
        lines.append(current)
    return lines


def _spark(draw, x, y, radius, color):
    # Match the glints on Seio's hair and magnifying glass.
    r = radius
    d = max(1, r // 3)
    draw.polygon(
        [
            (x, y - r),
            (x + d, y - d),
            (x + r, y),
            (x + d, y + d),
            (x, y + r),
            (x - d, y + d),
            (x - r, y),
            (x - d, y - d),
        ],
        fill=color,
    )


def _badge(draw, x, y, text, font, *, right=False):
    theme = THEME
    tone = "accent"
    if _WARNING.search(text):
        tone = "warning"
    elif any(word in text for word in ("停用", "暂停", "未命中", "未开启")):
        tone = "neutral"
    color = theme["muted"] if tone == "neutral" else theme[tone]
    width = round(font.getlength(text)) + (36 if right else 58)
    left = x - width if right else x
    draw.rounded_rectangle(
        (left, y - 22, left + width, y + 22),
        radius=22,
        fill=theme[tone + "_soft"] if right else theme["surface"],
    )
    if not right:
        draw.ellipse((left + 17, y - 6, left + 29, y + 6), fill=color)
    draw.text((left + width - 18, y - 1), text, anchor="rm", font=font, fill=color)


def _header(canvas, draw, card, height, subtitle, title_font, small_font, badge_font):
    theme = THEME
    margin, width = theme["margin"], canvas.width
    x = margin + 10
    # Keep the character in its own column even with long session IDs.
    portrait = 196
    center = width - margin - 126
    top = (height - portrait) // 2
    draw.ellipse(
        (center - 105, top + 6, center + 105, top + 202), fill=theme["surface"]
    )
    for dx, dy, size, color in (
        (-135, 73, 21, "gold"),
        (-155, 104, 10, "surface"),
        (105, 28, 10, "coral"),
        (127, 49, 16, "surface"),
        (116, 161, 13, "gold"),
    ):
        _spark(draw, center + dx, top + dy, size, theme[color])
    # Only plugin-owned status labels can switch the portrait, never chat text.
    pose = card.portrait
    if _WARNING.search(card.badge) or any(
        _WARNING.search(s.get("tag", "")) for s in card.sections[:8]
    ):
        pose = "error"
    for asset in (PORTRAITS.get(pose), LOGO):
        if asset is None:
            continue
        try:
            with Image.open(asset) as logo:
                mascot = logo.convert("RGBA").resize(
                    (portrait, portrait), Image.Resampling.LANCZOS
                )
                canvas.paste(mascot, (center - portrait // 2, top), mascot)
            break
        except OSError:
            continue
    else:
        _spark(draw, center, height // 2, 60, theme["gold"])
    _spark(draw, x + 14, 47, 17, theme["accent"])
    _spark(draw, x + 30, 34, 8, theme["gold"])
    draw.text(
        (x + 51, 45),
        "H I N D S I G H T",
        anchor="lm",
        font=badge_font,
        fill=theme["accent"],
    )
    badge = wrap_text(card.badge, badge_font, 194, 1)[0]
    available = center - 174 - x
    if badge:
        available -= 80 + round(badge_font.getlength(badge))
    title = wrap_text(card.title, title_font, available, 1)[0]
    end = x + round(title_font.getlength(title))
    draw.rounded_rectangle((x, 128, end, 140), 6, fill=theme["aqua"])
    draw.text((x, 102), title, anchor="lm", font=title_font, fill=theme["ink"])
    if badge:
        _badge(draw, end + 22, 108, badge, badge_font)
    for index, line in enumerate(subtitle):
        draw.text(
            (x, 170 + index * 34),
            line,
            anchor="lm",
            font=small_font,
            fill=theme["muted"],
        )


def _metrics(draw, metrics, top, widths, row_height, small_font, value_font):
    theme = THEME
    margin, width = theme["margin"], theme["width"]
    inner = width - 2 * margin
    columns = len(widths)
    for start in range(0, len(metrics), columns):
        row = metrics[start : start + columns]
        draw.rounded_rectangle(
            (margin, top, width - margin, top + row_height - 16),
            28,
            fill=theme["panel"],
        )
        left = margin
        for i, metric in enumerate(row):
            tile = inner if len(row) == 1 else widths[i]
            if i:
                draw.line(
                    (left, top + 24, left, top + row_height - 40),
                    fill=theme["panel_line"],
                    width=2,
                )
            center = left + tile // 2
            label = wrap_text(metric["label"], small_font, tile - 24, 1)[0]
            value = wrap_text(str(metric["value"]), value_font, tile - 24, 1)[0]
            draw.text(
                (center, top + 34),
                label,
                anchor="mm",
                font=small_font,
                fill=theme["panel_label"],
            )
            draw.text(
                (center, top + 79),
                value,
                anchor="mm",
                font=value_font,
                fill=theme["surface"],
            )
            if metric.get("progress") is not None:
                length = tile - 64
                progress = max(0, min(1, float(metric["progress"])))
                y = top + 116
                draw.rounded_rectangle(
                    (left + 32, y, left + 32 + length, y + 8),
                    4,
                    fill=theme["panel_line"],
                )
                if progress:
                    draw.rounded_rectangle(
                        (
                            left + 32,
                            y,
                            left + 32 + max(8, round(length * progress)),
                            y + 8,
                        ),
                        4,
                        fill=theme["aqua"] if i % 2 == 0 else theme["gold"],
                    )
            left += tile
        top += row_height


def render_card(card: Card, path: Path, get_font):
    """Draw a local PNG using the shared JSON theme and AstrBot's CJK fonts.

    Args:
        card: Bounded presentation content.
        path: Plugin-owned temporary image path.
        get_font: Font loader accepting a size and optional bold keyword.
    """
    theme = THEME
    width, margin = theme["width"], theme["margin"]
    inner = width - margin * 2
    body_font = get_font(theme["body_size"])
    small_font = get_font(theme["small_size"])
    badge_font = get_font(theme["small_size"], bold=True)
    title_font = get_font(theme["title_size"], bold=True)
    value_font = get_font(theme["value_size"], bold=True)
    label_font = get_font(theme["heading_size"], bold=True)
    line_height = theme["line_height"]
    subtitle = []
    if card.subtitle:
        parts = card.subtitle.split("\n", 1)
        for part in parts:
            subtitle.extend(wrap_text(part, small_font, inner - 316, 3 - len(parts)))
    header_height = 218 + max(0, len(subtitle) - 1) * 34
    metrics = card.metrics[:6]
    # Give the character count room for both numbers, without making all
    # four columns that wide. Fall back to two rows for unusually large values.
    widths = [inner // 2] * 2
    if len(metrics) == 4:
        sizes = [
            max(inner // 5, round(value_font.getlength(str(m["value"]))) + 44)
            for m in metrics
        ]
        extra = (inner - sum(sizes)) // 4
        if extra >= 0:
            widths = [size + extra for size in sizes]
    row_height = 162 if any(m.get("progress") is not None for m in metrics) else 132
    metrics_height = ceil(len(metrics) / len(widths)) * row_height

    # Measure the full sheet before allocating the canvas. Short dates share
    # the heading row; longer diagnostic details wrap below it.
    content_width = inner - 64
    sections = []
    for section in card.sections[:8]:
        tag = wrap_text(section.get("tag", ""), badge_font, 200, 1)[0]
        available = content_width - 48
        if tag:
            available -= 64 + round(badge_font.getlength(tag))
        title = wrap_text(section.get("title", ""), label_font, available, 1)[0]
        meta = (
            wrap_text(section["meta"], small_font, content_width, 2)
            if section.get("meta")
            else []
        )
        inline = (
            len(meta) == 1
            and label_font.getlength(title) + 28 + small_font.getlength(meta[0])
            <= available
        )
        limit = min(14, max(1, int(section.get("max_lines", 8))))
        if commands := section.get("commands"):
            body = commands[:limit]
        else:
            body = wrap_text(section.get("text", ""), body_font, content_width, limit)
        height = 98 + (0 if inline else len(meta) * 35) + len(body) * line_height
        sections.append((title, tag, meta, inline, body, height))
    footer = wrap_text(card.footer, small_font, inner - 110, 3) if card.footer else []
    sheet_top = header_height + metrics_height
    sheet_bottom = sheet_top + sum(s[-1] for s in sections)
    height = sheet_bottom + (len(footer) * 36 + 56 if footer else 0) + 36
    canvas = Image.new("RGB", (width, height), theme["background"])
    draw = ImageDraw.Draw(canvas)
    for x in range(0, width, 40):
        draw.line((x, 0, x, height), fill=theme["grid"], width=2)
    for y in range(0, height, 40):
        draw.line((0, y, width, y), fill=theme["grid"], width=2)
    _header(
        canvas, draw, card, header_height, subtitle, title_font, small_font, badge_font
    )
    _metrics(draw, metrics, header_height, widths, row_height, small_font, value_font)

    x, right = margin + 32, width - margin - 32
    if sections:
        draw.rounded_rectangle(
            (margin, sheet_top + 6, width - margin, sheet_bottom + 6),
            30,
            fill=theme["line"],
        )
        draw.rounded_rectangle(
            (margin, sheet_top, width - margin, sheet_bottom), 30, fill=theme["surface"]
        )
    y = sheet_top
    for index, (title, tag, meta, inline, body, section_height) in enumerate(sections):
        if index:
            for dash in range(x, right - 8, 18):
                draw.line((dash, y, dash + 9, y), fill=theme["line"], width=2)
        cy = y + 45
        ribbon = theme[("aqua", "gold", "coral")[index % 3]]
        draw.polygon(
            [
                (x, cy - 16),
                (x + 26, cy - 16),
                (x + 26, cy + 18),
                (x + 13, cy + 10),
                (x, cy + 18),
            ],
            fill=ribbon,
        )
        _spark(draw, x + 13, cy - 4, 8, theme["surface"])
        draw.text(
            (x + 44, cy - 2), title, anchor="lm", font=label_font, fill=theme["ink"]
        )
        if tag:
            _badge(draw, right, cy, tag, badge_font, right=True)
        text_y = y + 76
        if inline:
            draw.text(
                (x + 70 + round(label_font.getlength(title)), cy),
                meta[0],
                anchor="lm",
                font=small_font,
                fill=theme["muted"],
            )
        else:
            for line in meta:
                draw.text(
                    (x, text_y + 13),
                    line,
                    anchor="lm",
                    font=small_font,
                    fill=theme["muted"],
                )
                text_y += 35
        for line in body:
            left = x
            if isinstance(line, tuple):
                command, hint = line
                column = content_width // 2
                command = wrap_text(command, body_font, column - 20, 1)[0]
                draw.text(
                    (x, text_y + 17),
                    command,
                    anchor="lm",
                    font=body_font,
                    fill=theme["accent"],
                )
                left += column
                line = wrap_text(hint, body_font, content_width - column, 1)[0]
            draw.text(
                (left, text_y + 17),
                line,
                anchor="lm",
                font=body_font,
                fill=theme["ink"],
            )
            text_y += line_height
        y += section_height
    if footer:
        y = sheet_bottom + 20
        draw.rounded_rectangle(
            (margin, y, width - margin, height - 36), 22, fill=theme["note"]
        )
        _spark(draw, x + 4, y + 38, 18, theme["gold"])
        _spark(draw, x + 21, y + 24, 8, theme["coral"])
        for line in footer:
            draw.text(
                (x + 48, y + 34),
                line,
                anchor="lm",
                font=small_font,
                fill=theme["note_ink"],
            )
            y += 36
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        canvas.save(handle, format="PNG", optimize=True)
    path.chmod(0o600)
    canvas.close()
