"""Card style renderer: neon."""

from __future__ import annotations

from typing import Any

from ._shared import (
    CARD_WIDTH,
    COMMENT_MAX_LINES,
    CONTENT_WIDTH,
    CardContext,
    DESC_MAX_LINES,
    PADDING,
    _chamfer_mask,
    _ellipsize,
    _finish,
    _heading_metrics,
    _layout_chips,
    _luma,
    _paste_rounded,
    _refit_lines,
    _vgradient,
    _wrap_train,
    blend,
    draw_text,
    lighten,
)


def _render_neon(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    base_top = (15, 17, 27)
    base_bottom = (9, 10, 16)
    accent = lighten(ctx.accent, 0.16)
    if _luma(accent) < 120:
        accent = lighten(ctx.accent, 0.55)
    cyan = (0, 229, 255)
    pink = lighten(blend(accent, (255, 60, 180), 0.35), 0.12)
    text = (247, 249, 255)
    subtext = (192, 202, 223)
    meta = (142, 153, 178)

    title_font, title_lh = _heading_metrics(ctx, 40, 54)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(23, bold=True)
    meta_font = ctx.font(21)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(25, bold=True)

    blocks = ctx.comment_blocks
    wrapped: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped.append((block, _wrap_train(raw, comment_font, CONTENT_WIDTH - 68, COMMENT_MAX_LINES)))
    chip_rows = _layout_chips(ctx.chips, meta_font, 16, 12, CONTENT_WIDTH)
    title_lines = _refit_lines(ctx.title_lines, title_font, CONTENT_WIDTH - 8, 8, ctx.title_raw or None)
    desc_lines = _refit_lines(ctx.desc_lines, desc_font, CONTENT_WIDTH, DESC_MAX_LINES, ctx.desc_raw or None)
    cover_h = ctx.cover.size[1] if ctx.cover is not None else 0

    height = 92
    if cover_h:
        height += cover_h + 22
    height += 36
    if title_lines:
        height += len(title_lines) * title_lh
    if desc_lines:
        height += 10 + len(desc_lines) * 47
    if chip_rows:
        height += 18 + len(chip_rows) * 40 + (len(chip_rows) - 1) * 10
    if wrapped:
        height += 16 + 34
        for _b, lines in wrapped:
            height += 82 + len(lines) * 42
    height += 42 + PADDING
    height = max(height, 220)

    canvas = _vgradient(ctx.pil, (CARD_WIDTH, height), [base_top, base_bottom])
    # sparse cyber grid: only upper/right area so bottom-left stays pure base colour
    grid = Image.new("RGBA", (CARD_WIDTH, height), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grid)
    for x in range(430, CARD_WIDTH, 44):
        gdraw.line((x, 0, x, min(height, 260)), fill=cyan + (16,), width=1)
    for y in range(22, min(height, 260), 44):
        gdraw.line((430, y, CARD_WIDTH, y), fill=pink + (14,), width=1)
    canvas.alpha_composite(grid)
    grid.close()
    # diagonal corner slash + glow hotspot, kept away from bottom-left
    slash = Image.new("RGBA", (CARD_WIDTH, height), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(slash)
    sdraw.polygon([(CARD_WIDTH - 230, 0), (CARD_WIDTH, 0), (CARD_WIDTH, 150)], fill=accent + (46,))
    sdraw.line((CARD_WIDTH - 230, 0, CARD_WIDTH, 150), fill=accent + (170,), width=3)
    canvas.alpha_composite(slash)
    slash.close()
    draw = ImageDraw.Draw(canvas)

    # HUD top strip
    label_font = ctx.font(21, bold=True)
    icon = ctx.icon(24, (12, 12, 20) if _luma(accent) > 165 else (255, 255, 255))
    label = _ellipsize(ctx.platform, label_font, 260)
    tag_w = int(label_font.getlength(label)) + 54 + (28 if icon is not None else 0)
    draw.rectangle((PADDING, 26, PADDING + tag_w, 62), fill=accent)
    if icon is not None:
        canvas.paste(icon, (PADDING + 12, 32), icon)
    draw_text(
        draw,
        (PADDING + 14 + (26 if icon is not None else 0), 44),
        label,
        font=label_font,
        fill=(10, 10, 16) if _luma(accent) > 165 else (255, 255, 255),
        anchor="lm",
    )
    status = "SIGNAL // LOCAL"
    sw = meta_font.getlength(status)
    draw.ellipse((CARD_WIDTH - PADDING - sw - 20, 39, CARD_WIDTH - PADDING - sw - 8, 51), fill=cyan)
    draw_text(draw, (CARD_WIDTH - PADDING, 44), status, font=meta_font, fill=meta, anchor="rm")
    draw.line((PADDING, 76, CARD_WIDTH - PADDING, 76), fill=blend(base_top, accent, 0.55), width=1)

    cursor = 92
    if ctx.cover is not None:
        cover_w, cover_h = ctx.cover.size
        draw.rectangle((PADDING - 5, cursor - 5, PADDING + cover_w + 4, cursor + cover_h + 4), outline=accent, width=2)
        draw.rectangle((PADDING - 2, cursor - 2, PADDING + cover_w + 1, cursor + cover_h + 1), outline=cyan, width=1)
        _paste_rounded(canvas, ctx.pil, ctx.cover, PADDING, cursor, 4)
        cursor += cover_h + 22

    if ctx.author_text:
        draw.rectangle((PADDING, cursor + 4, PADDING + 4, cursor + 22), fill=pink)
        draw_text(
            draw,
            (PADDING + 14, cursor + 13),
            _ellipsize("@" + ctx.author_text, author_font, CONTENT_WIDTH - 20),
            font=author_font,
            fill=pink,
            anchor="lm",
        )
    cursor += 36

    if title_lines:
        for line in title_lines:
            draw_text(draw, (PADDING + 3, cursor + 3), line, font=title_font, fill=(0, 116, 132))
            draw_text(draw, (PADDING - 2, cursor - 1), line, font=title_font, fill=(122, 20, 70))
            draw_text(draw, (PADDING, cursor), line, font=title_font, fill=text)
            cursor += title_lh
    if desc_lines:
        cursor += 10
        for line in desc_lines:
            draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=subtext)
            cursor += 47

    if chip_rows:
        cursor += 18
        for row_index, row in enumerate(chip_rows):
            x = PADDING
            for label_text, chip_w in row:
                draw.rectangle((x, cursor, x + chip_w, cursor + 40), fill=blend(base_bottom, accent, 0.12), outline=blend(base_bottom, accent, 0.62), width=1)
                draw.rectangle((x, cursor, x + 4, cursor + 40), fill=cyan if row_index % 2 == 0 else accent)
                draw_text(draw, (x + 16, cursor + 20), label_text, font=meta_font, fill=(220, 227, 242), anchor="lm")
                x += chip_w + 12
            cursor += 40
            if row_index < len(chip_rows) - 1:
                cursor += 10

    if wrapped:
        cursor += 16
        draw_text(draw, (PADDING, cursor), "// 热评", font=ctx.font(22, bold=True), fill=accent)
        cursor += 34
        for index, (block, lines) in enumerate(wrapped):
            block_top = cursor
            block_h = 64 + len(lines) * 42
            layer = Image.new("RGBA", (CARD_WIDTH, height), (0, 0, 0, 0))
            ldraw = ImageDraw.Draw(layer)
            ldraw.rectangle((PADDING, block_top, PADDING + CONTENT_WIDTH - 1, block_top + block_h), fill=(17, 20, 33, 210), outline=blend(base_bottom, accent if index % 2 == 0 else cyan, 0.55), width=1)
            ldraw.rectangle((PADDING, block_top, PADDING + 4, block_top + block_h), fill=accent if index % 2 == 0 else cyan)
            canvas.alpha_composite(layer)
            layer.close()
            draw_text(draw, (PADDING + 18, block_top + 14), f"0{index + 1}", font=comment_author_font, fill=cyan if index % 2 == 0 else accent)
            if block.get("author"):
                draw_text(
                    draw,
                    (PADDING + 54, block_top + 14),
                    _ellipsize(str(block["author"]), comment_author_font, CONTENT_WIDTH - 190),
                    font=comment_author_font,
                    fill=text,
                )
            if block.get("likes", 0) > 0:
                likes_text = f"+{block['likes']}"
                likes_w = meta_font.getlength(likes_text)
                draw_text(draw, (PADDING + CONTENT_WIDTH - 18 - likes_w, block_top + 16), likes_text, font=meta_font, fill=pink)
            y = block_top + 52
            for line in lines:
                draw_text(draw, (PADDING + 20, y), line, font=comment_font, fill=subtext)
                y += 42
            cursor = block_top + block_h + 18

    footer_y = height - 42
    draw.line((PADDING, footer_y, CARD_WIDTH - PADDING, footer_y), fill=blend(base_top, accent, 0.38), width=1)
    draw_text(draw, (PADDING, footer_y + 20), "[ SYSTEM // PARSED ]", font=meta_font, fill=meta, anchor="lm")
    draw_text(draw, (CARD_WIDTH - PADDING, footer_y + 20), "LOCAL // OK", font=meta_font, fill=meta, anchor="rm")

    # neon double outline (chamfered top-left / bottom-right)
    outline = Image.new("RGBA", (CARD_WIDTH, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(outline)
    cut = 34
    pts = [(cut, 2), (CARD_WIDTH - 3, 2), (CARD_WIDTH - 3, height - 3 - cut), (CARD_WIDTH - 3 - cut, height - 3), (2, height - 3), (2, cut), (cut, 2)]
    odraw.line(pts, fill=accent + (255,), width=3)
    odraw.line([(cut + 8, 8), (CARD_WIDTH - 10, 8)], fill=cyan + (200,), width=1)
    canvas.alpha_composite(outline)
    outline.close()
    _chamfer_mask(canvas, ctx.pil, cut)
    return _finish(canvas)
