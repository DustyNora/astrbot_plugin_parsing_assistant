"""Card style renderer: aurora."""

from __future__ import annotations

from typing import Any

from ._shared import (
    CARD_WIDTH,
    COMMENT_MAX_LINES,
    CONTENT_WIDTH,
    CardContext,
    DESC_MAX_LINES,
    PADDING,
    _alpha_round_rect,
    _alpha_squircle_rect,
    _aurora_canvas,
    _ellipsize,
    _finish,
    _heading_metrics,
    _layout_chips,
    _luma,
    _mask_canvas,
    _paste_rounded,
    _refit_lines,
    _wrap_train,
    draw_text,
    lighten,
)


def _render_aurora(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    accent = ctx.accent
    if _luma(accent) < 138:
        accent = lighten(accent, 0.42)
    else:
        accent = lighten(accent, 0.18)
    teal = (110, 255, 214)
    text = (247, 250, 255)
    subtext = (220, 230, 246)
    meta = (168, 182, 206)

    title_font, title_lh = _heading_metrics(ctx, 40, 54)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(23, bold=True)
    badge_font = ctx.font(34, bold=True)
    meta_font = ctx.font(21)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(25, bold=True)

    blocks = ctx.comment_blocks
    wrapped: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped.append((block, _wrap_train(raw, comment_font, CONTENT_WIDTH - 76, COMMENT_MAX_LINES)))
    chip_rows = _layout_chips(ctx.chips, meta_font, 17, 10, CONTENT_WIDTH)
    inner_pad = 28
    panel_x = 24
    panel_w = CARD_WIDTH - panel_x * 2
    inner_w = panel_w - inner_pad * 2
    title_lines = _refit_lines(ctx.title_lines, title_font, inner_w, 8, ctx.title_raw or None)
    desc_lines = _refit_lines(ctx.desc_lines, desc_font, inner_w, DESC_MAX_LINES, ctx.desc_raw or None)
    panel_cover = None
    if ctx.show_cover and ctx.cover_bytes:
        panel_cover = ctx.prepare_cover(ctx.cover_bytes, inner_w)
    if panel_cover is None and ctx.cover is not None:
        panel_cover = ctx.cover
    cover_h = panel_cover.size[1] if panel_cover is not None else 0

    panel_body_h = inner_pad
    if cover_h:
        panel_body_h += cover_h + 22
    if title_lines:
        panel_body_h += len(title_lines) * title_lh
    if desc_lines:
        panel_body_h += 10 + len(desc_lines) * 47
    if chip_rows:
        panel_body_h += 18 + len(chip_rows) * 42 + (len(chip_rows) - 1) * 10
    if wrapped:
        panel_body_h += 18 + 34 + 20
        for _b, lines in wrapped:
            panel_body_h += 40 + len(lines) * 42 + 16
    panel_body_h += inner_pad

    sky_h = 158
    panel_top = sky_h - 34
    panel_h = panel_body_h
    total_h = panel_top + panel_h + 24
    total_h = max(total_h, 250)

    canvas = _aurora_canvas(ctx, CARD_WIDTH, total_h)
    # soft vignette behind panel
    vignette = Image.new("RGBA", (CARD_WIDTH, total_h), (0, 0, 0, 0))
    vdraw = ImageDraw.Draw(vignette)
    vdraw.rectangle((0, sky_h + 8, CARD_WIDTH, total_h), fill=(5, 9, 22, 50))
    canvas.alpha_composite(vignette)
    vignette.close()
    draw = ImageDraw.Draw(canvas)

    # sky header
    icon = ctx.icon(40, (255, 255, 255))
    header_x = PADDING + 6
    if icon is not None:
        canvas.paste(icon, (header_x, 30), icon)
        header_x += 52
    masthead = _ellipsize(ctx.platform, badge_font, 520)
    draw_text(draw, (header_x, 42), masthead, font=badge_font, fill=text, anchor="lm")
    byline = ("by " + ctx.author_text) if ctx.author_text else "AURORA · 夜间精选"
    draw_text(draw, (header_x, 78), _ellipsize(byline, author_font, 520), font=author_font, fill=teal, anchor="lm")
    draw_text(draw, (CARD_WIDTH - PADDING - 6, 42), "AURORA", font=meta_font, fill=(216, 228, 250), anchor="rm")
    for i in range(3):
        draw.ellipse((CARD_WIDTH - PADDING - 12 - i * 14, 70, CARD_WIDTH - PADDING - 6 - i * 14, 76), fill=(180, 255, 234))

    # frosted glass panel
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (panel_x, panel_top, panel_x + panel_w - 1, panel_top + panel_h - 1),
        30,
        fill=(10, 16, 34, 204),
        outline=(255, 255, 255, 68),
        width=2,
    )
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (panel_x + 12, panel_top + 10, panel_x + panel_w - 13, panel_top + 62),
        22,
        fill=(255, 255, 255, 18),
    )
    draw = ImageDraw.Draw(canvas)

    cursor = panel_top + inner_pad
    inner_x = panel_x + inner_pad
    if cover_h and panel_cover is not None:
        _paste_rounded(canvas, ctx.pil, panel_cover, inner_x, cursor, 24)
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (inner_x, cursor, inner_x + panel_cover.size[0] - 1, cursor + cover_h - 1),
            24,
            outline=(255, 255, 255, 90),
            width=1,
        )
        cursor += cover_h + 22

    if title_lines:
        for line in title_lines:
            draw_text(draw, (inner_x, cursor), line, font=title_font, fill=text)
            cursor += title_lh
    if desc_lines:
        cursor += 10
        for line in desc_lines:
            draw_text(draw, (inner_x, cursor), line, font=desc_font, fill=subtext)
            cursor += 47

    if chip_rows:
        cursor += 18
        for row_index, row in enumerate(chip_rows):
            x = inner_x
            for label_text, chip_w in row:
                _alpha_round_rect(
                    canvas,
                    ctx.pil,
                    (x, cursor, x + chip_w, cursor + 42),
                    15,
                    fill=(255, 255, 255, 24),
                    outline=(180, 255, 236, 86),
                    width=1,
                )
                draw_text(draw, (x + 17, cursor + 21), label_text, font=meta_font, fill=(224, 238, 250), anchor="lm")
                x += chip_w + 10
            cursor += 42
            if row_index < len(chip_rows) - 1:
                cursor += 10

    if wrapped:
        cursor += 18
        draw.ellipse((inner_x, cursor + 5, inner_x + 10, cursor + 15), fill=teal)
        draw_text(draw, (inner_x + 20, cursor), "热评", font=ctx.font(22, bold=True), fill=teal)
        cursor += 34
        comment_panel_top = cursor
        comment_panel_h = 20 + sum(40 + len(lines) * 42 + 16 for _b, lines in wrapped)
        _alpha_round_rect(
            canvas,
            ctx.pil,
            (inner_x, comment_panel_top, inner_x + inner_w - 1, comment_panel_top + comment_panel_h),
            22,
            fill=(5, 10, 24, 130),
            outline=(255, 255, 255, 36),
            width=1,
        )
        y = comment_panel_top + 18
        text_x = inner_x + 20
        right_x = inner_x + inner_w - 20
        for index, (block, lines) in enumerate(wrapped):
            if block.get("author"):
                draw_text(draw, (text_x, y), _ellipsize(str(block["author"]), comment_author_font, inner_w - 170), font=comment_author_font, fill=text)
            if block.get("likes", 0) > 0:
                likes_text = f"赞 {block['likes']}"
                likes_w = meta_font.getlength(likes_text)
                draw_text(draw, (right_x - likes_w, y + 2), likes_text, font=meta_font, fill=meta)
            y += 40
            for line in lines:
                draw_text(draw, (text_x, y), line, font=comment_font, fill=subtext)
                y += 42
            if index < len(wrapped) - 1:
                y += 8
                draw.line((text_x, y, right_x, y), fill=(255, 255, 255, 26), width=1)
                y += 10

    _mask_canvas(canvas, ctx.pil, 38)
    return _finish(canvas)
