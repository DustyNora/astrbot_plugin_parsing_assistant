"""Card style renderer: ticket."""

from __future__ import annotations

from typing import Any

from ._shared import (
    CARD_WIDTH,
    COMMENT_MAX_LINES,
    CONTENT_WIDTH,
    CardContext,
    PADDING,
    _accent_on,
    _alpha_round_rect,
    _alpha_squircle_rect,
    _draw_rotated_text,
    _ellipsize,
    _finish,
    _heading_metrics,
    _layout_chips,
    _luma,
    _mask_ticket,
    _paste_rounded,
    _vgradient,
    _wrap_train,
    blend,
    draw_text,
    lighten,
)


def _render_ticket(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    is_dark = ctx.is_dark
    accent_raw = ctx.accent
    if _luma(accent_raw) > 205:
        accent_raw = blend(accent_raw, (30, 20, 14), 0.30)
    if _luma(accent_raw) < 55:
        accent_raw = lighten(accent_raw, 0.22)
    accent = _accent_on(accent_raw, is_dark)
    if is_dark:
        paper_top = (34, 30, 35)
        paper_bottom = (25, 22, 27)
        stub_fill = (44, 39, 47)
        ink = (246, 238, 223)
        muted = (178, 164, 146)
        subtext = (218, 206, 188)
        rule = (92, 82, 72)
        frame = (226, 208, 176)
    else:
        paper_top = (252, 245, 229)
        paper_bottom = (243, 232, 209)
        stub_fill = (236, 222, 194)
        ink = (34, 29, 24)
        muted = (102, 86, 68)
        subtext = (64, 53, 41)
        rule = (186, 168, 138)
        frame = (64, 52, 40)

    title_font, title_lh = _heading_metrics(ctx, 40, 52)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(24, bold=True)
    badge_font = ctx.font(34, bold=True)
    meta_font = ctx.font(21)
    small_font = ctx.font(18)
    section_font = ctx.font(22, bold=True)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(25, bold=True)

    blocks = ctx.comment_blocks
    wrapped: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped.append((block, _wrap_train(raw, comment_font, CONTENT_WIDTH - 26, COMMENT_MAX_LINES)))
    chip_rows = _layout_chips(ctx.chips, meta_font, 14, 10, CONTENT_WIDTH - 20)
    cover_h = ctx.cover.size[1] if ctx.cover is not None else 0
    stub_h = 128

    main_h = 158
    if cover_h:
        main_h += cover_h + 22
    if ctx.title_lines:
        main_h += len(ctx.title_lines) * title_lh + 8
    if ctx.desc_lines:
        main_h += 6 + len(ctx.desc_lines) * 47
    if chip_rows:
        main_h += 16 + len(chip_rows) * 38 + (len(chip_rows) - 1) * 10
    if wrapped:
        main_h += 18 + 36 + 12 * (len(wrapped) - 1)
        for _b, lines in wrapped:
            main_h += 38 + len(lines) * 42 + 14
    main_h += 18
    height = max(main_h + stub_h, 280)
    stub_y = height - stub_h

    canvas = _vgradient(ctx.pil, (CARD_WIDTH, height), [paper_top, paper_bottom])
    draw = ImageDraw.Draw(canvas)
    # double ticket frame
    _alpha_round_rect(canvas, ctx.pil, (10, 10, CARD_WIDTH - 11, height - 11), 22, outline=frame, width=2)
    _alpha_round_rect(canvas, ctx.pil, (19, 19, CARD_WIDTH - 20, height - 20), 16, outline=rule, width=1)
    cursor = 34

    # top mini strip: ADMIT ONE + serial
    _alpha_round_rect(canvas, ctx.pil, (PADDING, cursor, PADDING + 134, cursor + 28), 5, fill=accent_raw)
    admit_ink = (255, 255, 255) if _luma(accent_raw) < 185 else (28, 20, 16)
    draw_text(draw, (PADDING + 67, cursor + 14), "ADMIT ONE", font=small_font, fill=admit_ink, anchor="mm")
    draw_text(draw, (CARD_WIDTH - PADDING, cursor + 14), "NO. 2026-001", font=small_font, fill=muted, anchor="rm")
    cursor += 30
    draw.line((PADDING, cursor + 6, CARD_WIDTH - PADDING, cursor + 6), fill=rule, width=1)
    cursor += 18

    # platform + author header
    icon = ctx.icon(34, accent)
    hx = PADDING
    if icon is not None:
        canvas.paste(icon, (hx, cursor + 4), icon)
        hx += 46
    platform_label = _ellipsize(ctx.platform, badge_font, CONTENT_WIDTH * 0.42)
    draw_text(draw, (hx, cursor + 28), platform_label, font=badge_font, fill=ink, anchor="lm")
    if ctx.author_text:
        ax = hx + int(badge_font.getlength(platform_label)) + 16
        author_avail = CARD_WIDTH - PADDING - 104 - ax
        if author_avail > 60:
            draw_text(
                draw,
                (ax, cursor + 30),
                _ellipsize("· " + ctx.author_text, author_font, author_avail),
                font=author_font,
                fill=muted,
                anchor="lm",
            )
    # rotated stamp lives in the header row, far from wrapped title lines
    stamp_center = (CARD_WIDTH - PADDING - 42, cursor + 26)
    stamp_layer = Image.new("RGBA", (CARD_WIDTH, height), (0, 0, 0, 0))
    stamp_draw = ImageDraw.Draw(stamp_layer)
    sr = 35
    stamp_draw.ellipse((stamp_center[0] - sr, stamp_center[1] - sr, stamp_center[0] + sr, stamp_center[1] + sr), outline=accent_raw + (205,), width=3)
    stamp_draw.ellipse((stamp_center[0] - sr + 6, stamp_center[1] - sr + 6, stamp_center[0] + sr - 6, stamp_center[1] + sr - 6), outline=accent_raw + (170,), width=1)
    canvas.alpha_composite(stamp_layer)
    stamp_layer.close()
    _draw_rotated_text(canvas, ctx, "精选", ctx.font(20, bold=True), accent_raw + (220,), stamp_center, 12)
    draw = ImageDraw.Draw(canvas)
    cursor += 56
    draw.line((PADDING, cursor + 8, CARD_WIDTH - PADDING, cursor + 8), fill=rule, width=1)
    cursor += 20

    if cover_h and ctx.cover is not None:
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING - 6, cursor - 6, PADDING + ctx.cover.size[0] + 5, cursor + cover_h + 5),
            16,
            fill=paper_top,
            outline=rule,
            width=1,
        )
        _paste_rounded(canvas, ctx.pil, ctx.cover, PADDING, cursor, 10)
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING, cursor, PADDING + ctx.cover.size[0] - 1, cursor + cover_h - 1),
            10,
            outline=frame,
            width=1,
        )
        cursor += cover_h + 22

    if ctx.title_lines:
        for line in ctx.title_lines:
            draw_text(draw, (PADDING, cursor), line, font=title_font, fill=ink)
            cursor += title_lh
        cursor += 8
    if ctx.desc_lines:
        cursor += 6
        for line in ctx.desc_lines:
            draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=subtext)
            cursor += 47

    if chip_rows:
        cursor += 16
        for row_index, row in enumerate(chip_rows):
            x = PADDING
            for label_text, chip_w in row:
                _alpha_round_rect(
                    canvas,
                    ctx.pil,
                    (x, cursor, x + chip_w, cursor + 38),
                    8,
                    fill=blend(paper_bottom, stub_fill, 0.55),
                    outline=rule,
                    width=1,
                )
                draw_text(draw, (x + 14, cursor + 19), label_text, font=meta_font, fill=ink if is_dark else muted, anchor="lm")
                x += chip_w + 10
            cursor += 38
            if row_index < len(chip_rows) - 1:
                cursor += 10

    if wrapped:
        cursor += 18
        label_fill = accent_raw
        label_ink = (255, 255, 255) if _luma(label_fill) < 185 else (28, 20, 16)
        _alpha_round_rect(canvas, ctx.pil, (PADDING, cursor, PADDING + 74, cursor + 30), 6, fill=label_fill)
        draw_text(draw, (PADDING + 37, cursor + 15), "热评", font=section_font, fill=label_ink, anchor="mm")
        draw_text(draw, (PADDING + 90, cursor + 15), "CRITICS' PICKS", font=small_font, fill=muted, anchor="lm")
        cursor += 36
        for index, (block, lines) in enumerate(wrapped):
            if block.get("author"):
                draw_text(draw, (PADDING, cursor), _ellipsize(str(block["author"]), comment_author_font, CONTENT_WIDTH - 160), font=comment_author_font, fill=accent_raw)
            if block.get("likes", 0) > 0:
                likes_text = f"赞 {block['likes']}"
                likes_w = meta_font.getlength(likes_text)
                draw_text(draw, (CARD_WIDTH - PADDING - likes_w, cursor + 2), likes_text, font=meta_font, fill=muted)
            cursor += 38
            for line in lines:
                draw_text(draw, (PADDING, cursor), line, font=comment_font, fill=subtext)
                cursor += 42
            cursor += 14
            if index < len(wrapped) - 1:
                x = PADDING
                while x < CARD_WIDTH - PADDING:
                    draw.line((x, cursor - 8, min(x + 7, CARD_WIDTH - PADDING), cursor - 8), fill=rule, width=1)
                    x += 14
                cursor += 12

    # bottom stub
    draw.rectangle((0, stub_y, CARD_WIDTH - 1, height - 1), fill=stub_fill)
    _alpha_round_rect(canvas, ctx.pil, (10, 10, CARD_WIDTH - 11, height - 11), 22, outline=frame, width=2)
    _alpha_round_rect(canvas, ctx.pil, (19, 19, CARD_WIDTH - 20, height - 20), 16, outline=rule, width=1)
    x = PADDING
    while x < CARD_WIDTH - PADDING:
        draw.line((x, stub_y, min(x + 14, CARD_WIDTH - PADDING), stub_y), fill=frame, width=2)
        x += 24
    stub_icon = ctx.icon(32, accent_raw)
    if stub_icon is not None:
        canvas.paste(stub_icon, (PADDING, stub_y + 18), stub_icon)
    stub_x = PADDING + (46 if stub_icon is not None else 0)
    draw_text(draw, (stub_x, stub_y + 32), _ellipsize(ctx.platform, ctx.font(24, bold=True), 280), font=ctx.font(24, bold=True), fill=ink, anchor="lm")
    stub_sub = ctx.author_text or "MEDIA TICKET"
    draw_text(draw, (stub_x, stub_y + 60), _ellipsize(stub_sub, meta_font, 300), font=meta_font, fill=muted, anchor="lm")
    draw_text(draw, (PADDING, stub_y + 88), "ROW 01  ·  SEAT 08  ·  单人票", font=small_font, fill=muted, anchor="lm")

    # barcode block on the right
    bars_right = CARD_WIDTH - PADDING - 6
    bars_left = bars_right - 168
    pattern = [2, 1, 3, 1, 2, 2, 1, 4, 1, 2, 3, 1, 1, 3, 2, 1, 4, 1, 2, 1, 3, 2, 1, 2]
    bx = bars_left
    for index, width_units in enumerate(pattern):
        bar_w = width_units + 2
        if index % 2 == 0:
            draw.rectangle((bx, stub_y + 22, bx + bar_w, stub_y + 70), fill=ink)
        bx += bar_w + 2
        if bx >= bars_right:
            break
    serial = "2026 001 08"
    draw_text(draw, (bars_right, stub_y + 88), serial, font=meta_font, fill=muted, anchor="rm")

    _mask_ticket(canvas, ctx.pil, 22, stub_y, 18)
    return _finish(canvas)
