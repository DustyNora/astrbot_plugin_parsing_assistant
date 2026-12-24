"""Card style renderer: terminal."""

from __future__ import annotations

from typing import Any

from ._shared import (
    CARD_WIDTH,
    COMMENT_MAX_LINES,
    CONTENT_WIDTH,
    CardContext,
    DESC_MAX_LINES,
    PADDING,
    _ellipsize,
    _finish,
    _heading_metrics,
    _layout_chips,
    _luma,
    _mask_canvas,
    _paste_rounded,
    _refit_lines,
    _wrap_train,
    draw_squircle_outline,
    draw_text,
    lighten,
)


def _render_terminal(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    bg = (10, 14, 20)
    chrome = (22, 27, 34)
    border = (48, 54, 61)
    text = (230, 237, 243)
    subtext = (194, 204, 216)
    meta = (128, 140, 156)
    green = (126, 231, 135)
    cyan = (86, 212, 221)
    amber = (255, 203, 107)
    accent = lighten(ctx.accent, 0.16)
    if _luma(accent) < 125:
        accent = lighten(ctx.accent, 0.52)

    title_font, title_lh = _heading_metrics(ctx, 35, 47)
    desc_font = ctx.font(30, body=True)
    prompt_font = ctx.font(24, bold=True)
    meta_font = ctx.font(21, bold=True)
    small_font = ctx.font(20)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(25, bold=True)
    chrome_font = ctx.font(20)

    blocks = ctx.comment_blocks
    wrapped: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped.append((block, _wrap_train(raw, comment_font, CONTENT_WIDTH - 74, COMMENT_MAX_LINES)))
    chip_rows = _layout_chips(ctx.chips, meta_font, 12, 8, CONTENT_WIDTH)
    title_lines = _refit_lines(ctx.title_lines, title_font, CONTENT_WIDTH - 28, 8, ctx.title_raw or None)
    desc_lines = _refit_lines(ctx.desc_lines, desc_font, CONTENT_WIDTH - 28, DESC_MAX_LINES, ctx.desc_raw or None)
    cover_h = ctx.cover.size[1] if ctx.cover is not None else 0
    chrome_h = 44

    height = chrome_h + 22 + 42
    if cover_h:
        height += 30 + cover_h + 20
    height += 20
    if title_lines:
        height += len(title_lines) * title_lh
    if desc_lines:
        height += 8 + len(desc_lines) * 47
    if chip_rows:
        height += 16 + 24 + len(chip_rows) * 36 + (len(chip_rows) - 1) * 8
    if wrapped:
        height += 16 + 42
        for _b, lines in wrapped:
            height += 40 + len(lines) * 42 + 16
    height += 34 + PADDING
    height = max(height, 220)

    canvas = Image.new("RGBA", (CARD_WIDTH, height), bg + (255,))
    draw = ImageDraw.Draw(canvas)
    # faint scanlines over the terminal body
    scan = Image.new("RGBA", (CARD_WIDTH, height), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(scan)
    for y in range(chrome_h + 4, height, 4):
        sdraw.line((1, y, CARD_WIDTH - 2, y), fill=(255, 255, 255, 8), width=1)
    canvas.alpha_composite(scan)
    scan.close()
    draw = ImageDraw.Draw(canvas)

    # window chrome
    draw.rectangle((0, 0, CARD_WIDTH - 1, chrome_h), fill=chrome)
    for i, color in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        cx = 24 + i * 21
        cy = chrome_h // 2
        draw.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=color)
    window_title = f"{ctx.platform} — {ctx.author_text}" if ctx.author_text else ctx.platform
    draw_text(draw, (CARD_WIDTH // 2, chrome_h // 2), _ellipsize(window_title, chrome_font, CARD_WIDTH - 250), font=chrome_font, fill=meta, anchor="mm")
    draw_text(draw, (CARD_WIDTH - PADDING, chrome_h // 2), "bash", font=small_font, fill=meta, anchor="rm")
    draw.line((0, chrome_h, CARD_WIDTH - 1, chrome_h), fill=border, width=1)

    cursor = chrome_h + 22
    # command line
    px = PADDING
    draw_text(draw, (px, cursor + 20), "$", font=prompt_font, fill=green, anchor="lm")
    px += int(prompt_font.getlength("$ ")) + 4
    draw_text(draw, (px, cursor + 20), "parse", font=prompt_font, fill=cyan, anchor="lm")
    px += int(prompt_font.getlength("parse  ")) + 4
    draw_text(draw, (px, cursor + 20), "--platform", font=small_font, fill=meta, anchor="lm")
    px += int(small_font.getlength("--platform ")) + 4
    platform_label = _ellipsize(ctx.platform, prompt_font, CONTENT_WIDTH * 0.45)
    draw_text(draw, (px, cursor + 20), platform_label, font=prompt_font, fill=amber, anchor="lm")
    cursor += 42

    if cover_h and ctx.cover is not None:
        cursor += 6
        draw_text(draw, (PADDING, cursor + 8), "# cover preview", font=small_font, fill=meta, anchor="lm")
        cursor += 30
        _paste_rounded(canvas, ctx.pil, ctx.cover, PADDING, cursor, 6)
        draw.rectangle((PADDING, cursor, PADDING + ctx.cover.size[0] - 1, cursor + cover_h - 1), outline=border, width=1)
        draw.rectangle((PADDING, cursor, PADDING + ctx.cover.size[0] - 1, cursor + 18), fill=(0, 0, 0))
        draw_text(draw, (PADDING + 8, cursor + 9), "preview.media", font=small_font, fill=green, anchor="lm")
        cursor += cover_h + 20

    cursor += 14
    dashes = "─" * 46
    draw_text(draw, (PADDING, cursor), dashes, font=small_font, fill=border)
    cursor += 20

    if title_lines:
        for index, line in enumerate(title_lines):
            if index == 0:
                draw_text(draw, (PADDING, cursor), ">", font=ctx.font(30, bold=True), fill=amber)
            draw_text(draw, (PADDING + 28, cursor), line, font=title_font, fill=text)
            cursor += title_lh
    if desc_lines:
        cursor += 8
        for line in desc_lines:
            draw_text(draw, (PADDING + 28, cursor), line, font=desc_font, fill=subtext)
            cursor += 47

    if chip_rows:
        cursor += 14
        draw_text(draw, (PADDING, cursor + 12), "tags:", font=meta_font, fill=meta, anchor="lm")
        cursor += 28
        for row_index, row in enumerate(chip_rows):
            x = PADDING + 28
            for label_text, chip_w in row:
                draw.rectangle((x, cursor, x + chip_w, cursor + 36), fill=(17, 23, 31), outline=(54, 70, 88), width=1)
                draw_text(draw, (x + 12, cursor + 18), "[" + label_text + "]", font=meta_font, fill=green, anchor="lm")
                x += chip_w + 8
            cursor += 36
            if row_index < len(chip_rows) - 1:
                cursor += 8

    if wrapped:
        cursor += 14
        draw_text(draw, (PADDING, cursor + 10), "# 热评", font=meta_font, fill=amber)
        cursor += 42
        for index, (block, lines) in enumerate(wrapped):
            draw_text(draw, (PADDING, cursor + 8), f"0{index + 1}", font=comment_author_font, fill=cyan, anchor="lm")
            draw.line((PADDING + 36, cursor, PADDING + 36, cursor + 40 + len(lines) * 42 - 6), fill=border, width=2)
            author_label = ("@" + str(block.get("author"))) if block.get("author") else "@unknown"
            draw_text(
                draw,
                (PADDING + 50, cursor + 10),
                _ellipsize(author_label, comment_author_font, CONTENT_WIDTH - 190),
                font=comment_author_font,
                fill=green,
                anchor="lm",
            )
            if block.get("likes", 0) > 0:
                likes_text = f"likes:{block['likes']}"
                likes_w = small_font.getlength(likes_text)
                draw_text(draw, (PADDING + CONTENT_WIDTH - likes_w, cursor + 10), likes_text, font=small_font, fill=meta, anchor="lm")
            cursor += 40
            for line in lines:
                draw_text(draw, (PADDING + 50, cursor), line, font=comment_font, fill=subtext)
                cursor += 42
            cursor += 16
            if index < len(wrapped) - 1:
                draw.line((PADDING + 36, cursor - 8, PADDING + CONTENT_WIDTH - 1, cursor - 8), fill=(38, 45, 55), width=1)

    footer_y = height - 38
    draw.line((PADDING, footer_y, PADDING + CONTENT_WIDTH - 1, footer_y), fill=border, width=1)
    draw_text(draw, (PADDING, footer_y + 19), "exit 0", font=small_font, fill=green, anchor="lm")
    draw_text(draw, (PADDING + CONTENT_WIDTH, footer_y + 19), "[ EOF ]", font=small_font, fill=meta, anchor="rm")

    draw_squircle_outline(canvas, ctx.pil, 14, border, 2)
    _mask_canvas(canvas, ctx.pil, 14)
    return _finish(canvas)
