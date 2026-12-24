"""Card style renderer: poster."""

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
    _compose_background,
    _ellipsize,
    _ensure_contrast,
    _finish,
    _heading_metrics,
    _layout_chips,
    _luma,
    _mask_canvas,
    _paste_rounded,
    _refit_lines,
    _wrap_train,
    blend,
    draw_text,
    lighten,
)


def _render_poster(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    accent = ctx.accent
    if _luma(accent) < 55:
        accent = lighten(accent, 0.20)
    # Guarantee white text on gradient stops AND core-colored badge label on
    # the white pill both meet >=4.5:1 contrast (prevents yellow/pastel-on-white
    # or white-on-pale-gradient washout).
    core = _ensure_contrast(accent, (255, 255, 255), 4.8)
    deep = blend(core, (16, 14, 34), 0.50)
    light = _ensure_contrast(lighten(core, 0.14), (255, 255, 255), 4.6)
    stops = [light, core, deep] if not ctx.is_dark else [blend(accent, (16, 14, 32), 0.20), blend(accent, (10, 10, 22), 0.55), (14, 12, 28)]
    text = (255, 255, 255)
    soft = (255, 255, 255)

    title_font, title_lh = _heading_metrics(ctx, 42, 56)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(24, bold=True)
    badge_font = ctx.font(25, bold=True)
    meta_font = ctx.font(21)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(25, bold=True)

    blocks = ctx.comment_blocks
    wrapped: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped.append((block, _wrap_train(raw, comment_font, CONTENT_WIDTH - 72, COMMENT_MAX_LINES)))
    chip_rows = _layout_chips(ctx.chips, meta_font, 18, 10, CONTENT_WIDTH)
    title_lines = _refit_lines(ctx.title_lines, title_font, CONTENT_WIDTH - 8, 8, ctx.title_raw or None)
    desc_lines = _refit_lines(ctx.desc_lines, desc_font, CONTENT_WIDTH - 8, DESC_MAX_LINES, ctx.desc_raw or None)
    cover_h = ctx.cover.size[1] if ctx.cover is not None else 0

    height = PADDING + 44
    if cover_h:
        height += 18 + cover_h + 26
    else:
        height += 22
    if title_lines:
        height += len(title_lines) * title_lh
    if desc_lines:
        height += 10 + len(desc_lines) * 47
    if chip_rows:
        height += 18 + len(chip_rows) * 42 + (len(chip_rows) - 1) * 10
    if wrapped:
        height += 18 + 36
        for _b, lines in wrapped:
            height += 82 + len(lines) * 42
    height += PADDING
    height = max(height, 220)

    canvas = _compose_background(
        ctx.pil,
        CARD_WIDTH,
        height,
        stops,
        [
            ((255, 255, 255), 0.12, 0.02, 480, 0.20),
            ((255, 238, 190), 0.92, 0.24, 460, 0.24),
            (core, 0.50, 0.98, 620, 0.22),
        ],
    )
    # Decorative poster geometry: large sun disc, outline ring, diagonal ribbon.
    deco = Image.new("RGBA", (CARD_WIDTH, height), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(deco)
    disc_r = 190
    ddraw.ellipse((CARD_WIDTH - 300, -90, CARD_WIDTH - 300 + disc_r * 2, -90 + disc_r * 2), fill=(255, 255, 255, 34))
    ddraw.ellipse((CARD_WIDTH - 356, 30, CARD_WIDTH + 50, 436), outline=(255, 255, 255, 82), width=2)
    ddraw.polygon([(-60, height * 0.72), (CARD_WIDTH * 0.58, height), (-60, height)], fill=(10, 8, 24, 46))
    ddraw.polygon([(CARD_WIDTH * 0.62, 0), (CARD_WIDTH + 80, 0), (CARD_WIDTH + 80, height * 0.28)], fill=(255, 255, 255, 24))
    canvas.alpha_composite(deco)
    deco.close()
    draw = ImageDraw.Draw(canvas)

    cursor = PADDING
    # white solid platform badge + author
    icon = ctx.icon(26, core)
    label = _ellipsize(ctx.platform, badge_font, CONTENT_WIDTH * 0.45)
    pill_w = int(badge_font.getlength(label)) + 42 + (34 if icon is not None else 0)
    pill_h = 44
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (PADDING, cursor, PADDING + pill_w, cursor + pill_h),
        22,
        fill=(255, 255, 255),
    )
    if icon is not None:
        canvas.paste(icon, (PADDING + 16, cursor + 9), icon)
    draw_text(draw, (PADDING + 18 + (34 if icon is not None else 0), cursor + pill_h / 2), label, font=badge_font, fill=core, anchor="lm")
    if ctx.author_text:
        author_line = "BY " + ctx.author_text
        draw_text(
            draw,
            (PADDING + CONTENT_WIDTH, cursor + pill_h / 2),
            _ellipsize(author_line, author_font, CONTENT_WIDTH - pill_w - 20),
            font=author_font,
            fill=soft,
            anchor="rm",
        )
    cursor += 44
    if cover_h:
        cursor += 18
        # white photo frame (squircle to match the masked cover)
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING - 5, cursor - 5, PADDING + ctx.cover.size[0] + 4, cursor + cover_h + 4),
            25,
            fill=(255, 255, 255),
        )
        _paste_rounded(canvas, ctx.pil, ctx.cover, PADDING, cursor, 20)
        cursor += cover_h + 26
    else:
        cursor += 22

    if title_lines:
        for line in title_lines:
            draw_text(draw, (PADDING + 3, cursor + 3), line, font=title_font, fill=(20, 14, 36))
            draw_text(draw, (PADDING, cursor), line, font=title_font, fill=text)
            cursor += title_lh
    if desc_lines:
        cursor += 10
        for line in desc_lines:
            draw_text(draw, (PADDING + 2, cursor + 2), line, font=desc_font, fill=(20, 14, 36))
            draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=(255, 255, 255))
            cursor += 47

    if chip_rows:
        cursor += 18
        for row_index, row in enumerate(chip_rows):
            x = PADDING
            for label_text, chip_w in row:
                _alpha_round_rect(
                    canvas,
                    ctx.pil,
                    (x, cursor, x + chip_w, cursor + 42),
                    21,
                    fill=(255, 255, 255, 44),
                    outline=(255, 255, 255, 180),
                    width=1,
                )
                draw_text(draw, (x + 18, cursor + 21), label_text, font=meta_font, fill=(255, 255, 255), anchor="lm")
                x += chip_w + 10
            cursor += 42
            if row_index < len(chip_rows) - 1:
                cursor += 10

    if wrapped:
        cursor += 18
        draw_text(draw, (PADDING, cursor), "热评", font=ctx.font(23, bold=True), fill=(255, 255, 255))
        draw.rectangle((PADDING + 54, cursor + 10, PADDING + 112, cursor + 14), fill=(255, 255, 255))
        cursor += 36
        for index, (block, lines) in enumerate(wrapped):
            block_h = 64 + len(lines) * 42
            _alpha_round_rect(
                canvas,
                ctx.pil,
                (PADDING, cursor, PADDING + CONTENT_WIDTH - 1, cursor + block_h),
                22,
                fill=(12, 10, 26, 150),
                outline=(255, 255, 255, 76),
                width=1,
            )
            draw_text(draw, (PADDING + 22, cursor + 14), "“", font=ctx.font(36, bold=True), fill=(255, 255, 255))
            author_label = str(block.get("author") or "")
            if author_label:
                draw_text(
                    draw,
                    (PADDING + 58, cursor + 15),
                    _ellipsize(author_label, comment_author_font, CONTENT_WIDTH - 190),
                    font=comment_author_font,
                    fill=(255, 255, 255),
                )
            if block.get("likes", 0) > 0:
                likes_text = f"赞 {block['likes']}"
                likes_w = meta_font.getlength(likes_text)
                draw_text(draw, (PADDING + CONTENT_WIDTH - 20 - likes_w, cursor + 17), likes_text, font=meta_font, fill=(255, 255, 255), anchor="lm")
            y = cursor + 52
            for line in lines:
                draw_text(draw, (PADDING + 26, y), line, font=comment_font, fill=(250, 248, 255))
                y += 42
            cursor += block_h + 18

    _mask_canvas(canvas, ctx.pil, 40)
    return _finish(canvas)
