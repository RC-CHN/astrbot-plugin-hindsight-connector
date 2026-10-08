"""Local, bounded memory cards with a readable text fallback."""

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

THEME = json.loads(
    (Path(__file__).resolve().parents[1] / "templates" / "card.json").read_text(
        encoding="utf-8"
    )
)


def display_time(value) -> str:
    """Format API or local timestamps in the bot host's local time zone.

    Args:
        value: Epoch seconds or an ISO timestamp.

    Returns:
        A compact, readable timestamp, or a placeholder when unavailable.
    """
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
            blocks.append(heading + "\n" + section.get("text", ""))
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
    for character in text.replace("\r", "").replace("\t", "  ")[:12000]:
        if character == "\n" or (
            current and font.getlength(current + character) > width
        ):
            lines.append(current)
            current = "" if character == "\n" else character
            if len(lines) >= max_lines:
                last = lines[-1]
                while last and font.getlength(last + "…") > width:
                    last = last[:-1]
                lines[-1] = last + "…"
                return lines
        else:
            current += character
    if current or not lines:
        lines.append(current)
    return lines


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
    title_font = get_font(theme["title_size"], bold=True)
    value_font = get_font(theme["value_size"], bold=True)
    label_font = get_font(theme["body_size"], bold=True)
    line_height = theme["line_height"]
    # Precompute all text heights; never render an unbounded conversation image.
    subtitle = wrap_text(card.subtitle, small_font, inner, 2) if card.subtitle else []
    sections = []
    for section in card.sections[:8]:
        body = wrap_text(
            section.get("text", ""),
            body_font,
            inner - 48,
            min(14, max(1, int(section.get("max_lines", 8)))),
        )
        meta = (
            wrap_text(section.get("meta", ""), small_font, inner - 48, 2)
            if section.get("meta")
            else []
        )
        height = 72 + len(meta) * 29 + len(body) * line_height + 16
        sections.append((section, body, meta, height))
    footer = wrap_text(card.footer, small_font, inner, 3) if card.footer else []
    metrics = card.metrics[:6]
    metrics_height = ((len(metrics) + 1) // 2) * 130
    header_height = 146 + len(subtitle) * 30
    height = (
        header_height
        + metrics_height
        + sum(item[3] + 16 for item in sections)
        + len(footer) * 29
        + 58
    )
    canvas = Image.new("RGB", (width, height), theme["background"])
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(
        (margin, 34, margin + 7, 104), radius=3, fill=theme["accent"]
    )
    draw.text(
        (margin + 22, 29), "HINDSIGHT  /  MEMORY", font=small_font, fill=theme["muted"]
    )
    title = wrap_text(card.title, title_font, inner - 185, 1)[0]
    draw.text((margin + 20, 62), title, font=title_font, fill=theme["ink"])
    if card.badge:
        badge_color, badge_background = theme["accent"], theme["accent_soft"]
        if any(word in card.badge for word in ("失败", "超时", "未配置")):
            badge_color, badge_background = theme["warning"], theme["warning_soft"]
        elif any(word in card.badge for word in ("停用", "暂停", "未命中")):
            badge_color, badge_background = theme["muted"], theme["neutral_soft"]
        badge = wrap_text(card.badge, small_font, 150, 1)[0]
        badge_width = min(170, int(small_font.getlength(badge)) + 28)
        x = width - margin - badge_width
        draw.rounded_rectangle(
            (x, 65, x + badge_width, 103), radius=19, fill=badge_background
        )
        draw.text((x + 14, 68), badge, font=small_font, fill=badge_color)
    y = 124
    for line in subtitle:
        draw.text((margin, y), line, font=small_font, fill=theme["muted"])
        y += 30
    y += 22
    tile_width = (inner - 16) // 2
    for index, metric in enumerate(metrics):
        x = margin + (index % 2) * (tile_width + 16)
        top = y + (index // 2) * 130
        draw.rounded_rectangle(
            (x, top, x + tile_width, top + 114), radius=16, fill=theme["surface"]
        )
        draw.text(
            (x + 22, top + 13), metric["label"], font=small_font, fill=theme["muted"]
        )
        value = wrap_text(str(metric["value"]), value_font, tile_width - 44, 1)[0]
        draw.text((x + 22, top + 45), value, font=value_font, fill=theme["ink"])
        if metric.get("progress") is not None:
            bar_width = tile_width - 44
            progress = max(0, min(1, float(metric["progress"])))
            draw.rounded_rectangle(
                (x + 22, top + 97, x + 22 + bar_width, top + 102),
                radius=2,
                fill=theme["line"],
            )
            if progress:
                draw.rounded_rectangle(
                    (
                        x + 22,
                        top + 97,
                        x + 22 + max(5, int(bar_width * progress)),
                        top + 102,
                    ),
                    radius=2,
                    fill=theme["accent"],
                )
    y += metrics_height
    for section, body, meta, section_height in sections:
        draw.rounded_rectangle(
            (margin, y, width - margin, y + section_height),
            radius=18,
            fill=theme["surface"],
            outline=theme["line"],
        )
        title = wrap_text(section.get("title", ""), label_font, inner - 235, 1)[0]
        draw.text((margin + 24, y + 18), title, font=label_font, fill=theme["ink"])
        tag = section.get("tag", "")
        if tag:
            tag = wrap_text(tag, small_font, 160, 1)[0]
            x = width - margin - 24 - int(small_font.getlength(tag))
            tag_color = theme["accent"]
            if any(
                word in tag
                for word in (
                    "失败",
                    "超时",
                    "异常",
                    "拒绝",
                    "不足",
                    "不存在",
                    "受限",
                    "无效",
                    "无法",
                    "重定向",
                    "繁忙",
                )
            ):
                tag_color = theme["warning"]
            elif any(word in tag for word in ("暂停", "未配置")):
                tag_color = theme["muted"]
            draw.text((x, y + 21), tag, font=small_font, fill=tag_color)
        text_y = y + 64
        for line in meta:
            draw.text((margin + 24, text_y), line, font=small_font, fill=theme["muted"])
            text_y += 29
        for line in body:
            draw.text((margin + 24, text_y), line, font=body_font, fill=theme["ink"])
            text_y += line_height
        y += section_height + 16
    y += 14
    for line in footer:
        draw.text((margin, y), line, font=small_font, fill=theme["muted"])
        y += 29
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, format="PNG", optimize=True)
    path.chmod(0o600)
    canvas.close()
