"""Card style renderer: frosted."""

from __future__ import annotations

from typing import Any

from ._shared import (
    CARD_WIDTH,
    CONTENT_WIDTH,
    CardContext,
    PADDING,
    _accent_on,
    _alpha_line,
    _alpha_round_rect,
    _alpha_squircle_rect,
    _comment_panel_height,
    _compose_background,
    _cover_backdrop,
    _draw_avatar,
    _ellipsize,
    _finish,
    _heading_metrics,
    _layout_chips,
    _mask_canvas,
    _paste_rounded,
    _pill_layout,
    _stack_height,
    _vgradient,
    blend,
    draw_text,
    lighten,
)


def _render_frosted(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    is_dark = ctx.is_dark
    accent = _accent_on(ctx.accent, is_dark)
    title_font, title_lh = _heading_metrics(ctx, 40, 54)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(28, bold=True)
    badge_font = ctx.font(22, bold=True)
    meta_font = ctx.font(22)
    section_font = ctx.font(22, bold=True)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(26, bold=True)

    chip_rows = _layout_chips(ctx.chips, meta_font, 17, 10, CONTENT_WIDTH)
    cover_h = ctx.cover.size[1] if ctx.cover is not None else 0
    height = _stack_height(ctx, chip_rows, ctx.comment_blocks, cover_h)

    if is_dark:
        stops = [blend((25, 25, 27), ctx.accent, 0.10), (17, 17, 19), (22, 22, 25)]
        glows = [
            (lighten(ctx.accent, 0.20), 0.10, 0.02, 720, 0.22),
            ((255, 250, 240), 0.92, 0.08, 620, 0.08),
        ]
        panel_fill = (25, 25, 28, 196)
        panel_outline = (255, 255, 255, 34)
        text = (244, 242, 237)
        subtext = (214, 211, 204)
        meta = (164, 160, 152)
        divider = (255, 255, 255, 28)
        chip_fill = (255, 255, 255, 18)
        chip_outline = (255, 255, 255, 38)
        inner_fill = (12, 12, 14, 96)
        inner_outline = (255, 255, 255, 24)
        pill_fill = (255, 255, 255, 20)
        pill_outline = (255, 255, 255, 44)
    else:
        stops = [blend(ctx.accent, (255, 255, 255), 0.91), (251, 250, 247), (243, 241, 236)]
        glows = [
            (ctx.accent, 0.06, 0.02, 740, 0.16),
            ((255, 255, 255), 0.86, 0.10, 620, 0.20),
        ]
        panel_fill = (255, 255, 255, 208)
        panel_outline = (255, 255, 255, 220)
        text = (25, 24, 22)
        subtext = (52, 50, 46)
        meta = (98, 94, 86)
        divider = (25, 24, 22, 22)
        chip_fill = (255, 255, 255, 160)
        chip_outline = (25, 24, 22, 22)
        inner_fill = (250, 248, 244, 190)
        inner_outline = (25, 24, 22, 20)
        pill_fill = (255, 255, 255, 170)
        pill_outline = (25, 24, 22, 26)

    backdrop = _cover_backdrop(ctx, CARD_WIDTH, height)
    if backdrop is not None:
        try:
            wash = _vgradient(
                ctx.pil,
                (CARD_WIDTH, height),
                [
                    blend(ctx.accent, (255, 255, 255), 0.88) if not is_dark else blend((24, 24, 27), ctx.accent, 0.14),
                    (246, 244, 240) if not is_dark else (18, 18, 20),
                ],
            )
            wash.putalpha(88 if is_dark else 72)
            backdrop.alpha_composite(wash)
            wash.close()
        except Exception:
            pass
        # 封面背景路径不使用渐变画布：跳过 _compose_background 的绘制与缩放。
        canvas = backdrop
    else:
        canvas = _compose_background(ctx.pil, CARD_WIDTH, height, stops, glows)
    # Flat paper sheet with a single hairline top accent (no glossy band).
    _alpha_squircle_rect(
        canvas,
        ctx.pil,
        (0, 0, CARD_WIDTH - 1, height - 1),
        40,
        fill=panel_fill,
        outline=panel_outline,
        width=2,
    )
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (PADDING, 18, PADDING + 64, 21),
        2,
        fill=accent,
    )
    draw = ImageDraw.Draw(canvas)

    cursor = PADDING
    if ctx.cover is not None:
        cover_w, cover_h = ctx.cover.size
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING - 4, cursor - 4, PADDING + cover_w + 3, cursor + cover_h + 3),
            32,
            fill=(255, 255, 255, 24 if is_dark else 86),
            outline=(255, 255, 255, 58 if is_dark else 160),
            width=1,
        )
        _paste_rounded(canvas, ctx.pil, ctx.cover, PADDING, cursor, 28)
        cursor += cover_h + 24

    # Header: avatar + author + translucent platform pill.
    row_y = cursor
    header_h = 46
    lead = _draw_avatar(ctx, canvas, draw, PADDING, row_y, header_h)
    label, _icon, pill_w = _pill_layout(ctx, badge_font)
    pill_h = 42
    pill_x = PADDING + CONTENT_WIDTH - pill_w
    pill_y = row_y + (header_h - pill_h) // 2
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (pill_x, pill_y, pill_x + pill_w, pill_y + pill_h),
        21,
        fill=pill_fill,
        outline=pill_outline,
        width=1,
    )
    badge_icon = ctx.icon(26, accent)
    if badge_icon is not None:
        canvas.paste(
            badge_icon,
            (pill_x + 18, pill_y + (pill_h - badge_icon.size[1]) // 2),
            badge_icon,
        )
    draw_text(draw,
        (pill_x + 18 + (34 if badge_icon is not None else 0), pill_y + pill_h / 2),
        label,
        font=badge_font,
        fill=accent,
        anchor="lm",
    )
    author_x = PADDING + lead
    if ctx.author_text:
        avail = pill_x - 16 - author_x
        if avail > 40:
            draw_text(draw,
                (author_x, row_y + header_h / 2),
                _ellipsize(ctx.author_text, author_font, avail),
                font=author_font,
                fill=text,
                anchor="lm",
            )
    cursor += header_h

    if ctx.title_lines:
        cursor += 20
        for line in ctx.title_lines:
            draw_text(draw, (PADDING, cursor), line, font=title_font, fill=text)
            cursor += title_lh
    if ctx.desc_lines:
        cursor += 12
        for line in ctx.desc_lines:
            draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=subtext)
            cursor += 47

    if chip_rows or ctx.comment_blocks:
        cursor += 12
        _alpha_line(
            canvas,
            ctx.pil,
            (PADDING, cursor, PADDING + CONTENT_WIDTH - 1, cursor),
            divider,
            1,
        )
        cursor += 15

    if chip_rows:
        for row_index, chip_row in enumerate(chip_rows):
            chip_x = PADDING
            for label_text, chip_width in chip_row:
                _alpha_round_rect(
                    canvas,
                    ctx.pil,
                    (chip_x, cursor, chip_x + chip_width, cursor + 42),
                    15,
                    fill=chip_fill,
                    outline=chip_outline,
                    width=1,
                )
                draw_text(draw,
                    (chip_x + 17, cursor + 21),
                    label_text,
                    font=meta_font,
                    fill=text if is_dark else subtext,
                    anchor="lm",
                )
                chip_x += chip_width + 10
            cursor += 42
            if row_index < len(chip_rows) - 1:
                cursor += 10

    if ctx.comment_blocks:
        if chip_rows:
            cursor += 22
        dot_y = cursor + 11
        draw.ellipse((PADDING, dot_y - 5, PADDING + 10, dot_y + 5), fill=accent)
        draw_text(draw,
            (PADDING + 20, cursor),
            "热评",
            font=section_font,
            fill=text,
        )
        cursor += 34
        panel_top = cursor
        panel_h = _comment_panel_height(ctx.comment_blocks)
        _alpha_round_rect(
            canvas,
            ctx.pil,
            (PADDING, panel_top, PADDING + CONTENT_WIDTH - 1, panel_top + panel_h),
            24,
            fill=inner_fill,
            outline=inner_outline,
            width=1,
        )
        y = panel_top + 20
        inner_left = PADDING + 20
        inner_right = PADDING + CONTENT_WIDTH - 21
        for index, block in enumerate(ctx.comment_blocks):
            if block["author"]:
                draw_text(draw,
                    (inner_left, y),
                    _ellipsize(block["author"], comment_author_font, CONTENT_WIDTH - 150),
                    font=comment_author_font,
                    fill=text,
                )
            if block["likes"] > 0:
                likes_text = f"赞 {block['likes']}"
                likes_w = meta_font.getlength(likes_text)
                draw_text(draw,
                    (inner_right - likes_w, y + 2),
                    likes_text,
                    font=meta_font,
                    fill=meta,
                )
            y += 40
            for line in block["lines"]:
                draw_text(draw, (inner_left, y), line, font=comment_font, fill=subtext)
                y += 42
            if index < len(ctx.comment_blocks) - 1:
                y += 16
                _alpha_line(
                    canvas,
                    ctx.pil,
                    (inner_left, y, inner_right, y),
                    (255, 255, 255, 30) if is_dark else (20, 22, 29, 22),
                    1,
                )
                y += 16

    _mask_canvas(canvas, ctx.pil, 40)
    return _finish(canvas)
