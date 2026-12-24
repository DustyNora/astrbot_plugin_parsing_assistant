"""Card style renderer: bento."""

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
    _draw_avatar,
    _ellipsize,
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
)


def _render_bento(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    is_dark = ctx.is_dark
    accent_raw = ctx.accent
    if _luma(accent_raw) > 210:
        accent_raw = blend(accent_raw, (20, 20, 30), 0.25)
    if is_dark:
        bg = (9, 10, 14)
        tile = (24, 26, 33)
        text = (244, 246, 250)
        sub = (204, 212, 226)
        meta = (146, 154, 170)
        border = (48, 52, 64)
        cool = (90, 160, 255)
    else:
        bg = (235, 239, 245)
        tile = (255, 255, 255)
        text = (22, 24, 30)
        sub = (54, 62, 76)
        meta = (102, 112, 128)
        border = (219, 224, 234)
        cool = (90, 150, 245)

    title_font, title_lh = _heading_metrics(ctx, 40, 52)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(27, bold=True)
    badge_font = ctx.font(26, bold=True)
    meta_font = ctx.font(21)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(24, bold=True)
    comment_meta_font = ctx.font(20)
    gap = 14

    block_platform_text = (255, 255, 255) if _luma(accent_raw) < 185 else (22, 20, 26)
    platform_icon_color = (255, 255, 255) if _luma(accent_raw) < 185 else (22, 20, 26)

    title_lines = _refit_lines(ctx.title_lines, title_font, CONTENT_WIDTH - 66, 8, ctx.title_raw or None)
    desc_lines = _refit_lines(ctx.desc_lines, desc_font, CONTENT_WIDTH - 66, DESC_MAX_LINES, ctx.desc_raw or None)
    chip_rows = _layout_chips(ctx.chips, meta_font, 16, 10, CONTENT_WIDTH)
    cover_h = ctx.cover.size[1] if ctx.cover is not None else 0
    header_h = 76
    article_h = 0
    if title_lines or desc_lines:
        article_h = 26 * 2 + len(title_lines) * title_lh
        if title_lines and desc_lines:
            article_h += 8
        if desc_lines:
            article_h += len(desc_lines) * 47

    blocks = ctx.comment_blocks
    cols = 1 if len(blocks) == 1 else 2
    col_w = CONTENT_WIDTH if cols == 1 else (CONTENT_WIDTH - gap) // 2
    wrapped: list[tuple[dict[str, Any], list[str], int]] = []
    for block in blocks:
        raw_text = str(block.get("text") or "".join(block.get("lines", [])))
        lines = _wrap_train(raw_text, comment_font, col_w - 40, COMMENT_MAX_LINES)
        tile_h = 20 * 2 + 60 + len(lines) * 42
        wrapped.append((block, lines, tile_h))
    comment_rows: list[int] = []
    for start in range(0, len(wrapped), cols):
        row_items = wrapped[start : start + cols]
        comment_rows.append(max(item[2] for item in row_items))
    comments_grid_h = sum(comment_rows) + gap * max(0, len(comment_rows) - 1)

    height = PADDING
    height += header_h
    if cover_h:
        height += gap + cover_h
    if article_h:
        height += gap + article_h
    if chip_rows:
        height += gap + len(chip_rows) * 44 + (len(chip_rows) - 1) * 10
    if wrapped:
        height += gap + 32 + comments_grid_h
    height += PADDING
    height = max(height, 220)

    canvas = Image.new("RGBA", (CARD_WIDTH, height), bg + (255,))
    draw = ImageDraw.Draw(canvas)
    cursor = PADDING

    # --- saturated platform tile + soft author tile ---
    platform_name = _ellipsize(ctx.platform, badge_font, 250)
    platform_icon = ctx.icon(30, platform_icon_color)
    icon_room = platform_icon.size[0] + 12 if platform_icon is not None else 0
    platform_w = max(230, min(360, icon_room + int(badge_font.getlength(platform_name)) + 56))
    author_w = CONTENT_WIDTH - gap - platform_w
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (PADDING + platform_w + gap, cursor, PADDING + CONTENT_WIDTH - 1, cursor + header_h),
        24,
        fill=blend(tile, accent_raw, 0.15 if not is_dark else 0.26),
        outline=blend(border, accent_raw, 0.36),
        width=1,
    )
    px = PADDING + platform_w + gap
    lead = _draw_avatar(ctx, canvas, draw, px + 14, cursor, header_h)
    author_label = ctx.author_text or "内容摘要"
    draw_text(
        draw,
        (px + 14 + lead, cursor + header_h / 2),
        _ellipsize(author_label, author_font, author_w - 28 - lead),
        font=author_font,
        fill=text if ctx.author_text else sub,
        anchor="lm",
    )
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (PADDING, cursor, PADDING + platform_w, cursor + header_h),
        24,
        fill=accent_raw,
    )
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (PADDING + 10, cursor + 10, PADDING + platform_w - 11, cursor + header_h - 11),
        17,
        outline=blend(accent_raw, (255, 255, 255), 0.34),
        width=1,
    )
    if platform_icon is not None:
        canvas.paste(platform_icon, (PADDING + 22, cursor + (header_h - platform_icon.size[1]) // 2), platform_icon)
    draw_text(draw, (PADDING + 24 + icon_room, cursor + header_h / 2), platform_name, font=badge_font, fill=block_platform_text, anchor="lm")
    cursor += header_h

    if cover_h and ctx.cover is not None:
        cursor += gap
        _paste_rounded(canvas, ctx.pil, ctx.cover, PADDING, cursor, 24)
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING, cursor, PADDING + ctx.cover.size[0] - 1, cursor + cover_h - 1),
            24,
            outline=blend(border, accent_raw, 0.30),
            width=1,
        )
        cursor += cover_h

    if article_h:
        cursor += gap
        _alpha_round_rect(
            canvas,
            ctx.pil,
            (PADDING, cursor, PADDING + CONTENT_WIDTH - 1, cursor + article_h),
            24,
            fill=blend(tile, accent_raw, 0.08 if not is_dark else 0.16),
            outline=blend(border, accent_raw, 0.28),
            width=1,
        )
        _alpha_round_rect(
            canvas,
            ctx.pil,
            (PADDING + 22, cursor + 24, PADDING + 28, cursor + article_h - 24),
            3,
            fill=accent_raw,
        )
        inner_y = cursor + 26
        if title_lines:
            for line in title_lines:
                draw_text(draw, (PADDING + 42, inner_y), line, font=title_font, fill=text)
                inner_y += title_lh
            if desc_lines:
                inner_y += 8
        if desc_lines:
            for line in desc_lines:
                draw_text(draw, (PADDING + 42, inner_y), line, font=desc_font, fill=sub)
                inner_y += 47
        cursor += article_h

    if chip_rows:
        cursor += gap
        for row_index, row in enumerate(chip_rows):
            x = PADDING
            for index, (label_text, chip_w) in enumerate(row):
                fill = blend(tile, accent_raw, 0.17) if (index + row_index) % 2 == 0 else tile
                _alpha_round_rect(
                    canvas,
                    ctx.pil,
                    (x, cursor, x + chip_w, cursor + 44),
                    16,
                    fill=fill,
                    outline=blend(border, accent_raw, 0.24),
                    width=1,
                )
                draw_text(draw, (x + 16, cursor + 22), label_text, font=meta_font, fill=text if fill != tile else sub, anchor="lm")
                x += chip_w + 10
            cursor += 44
            if row_index < len(chip_rows) - 1:
                cursor += 10

    if wrapped:
        cursor += gap
        _alpha_round_rect(
            canvas,
            ctx.pil,
            (PADDING, cursor, PADDING + 8, cursor + 18),
            4,
            fill=accent_raw,
        )
        draw_text(draw, (PADDING + 18, cursor + 13), "热评", font=ctx.font(22, bold=True), fill=text, anchor="lm")
        cursor += 32
        for row_index, row_start in enumerate(range(0, len(wrapped), cols)):
            row_h = comment_rows[row_index]
            row_items = wrapped[row_start : row_start + cols]
            for col_index, (block, lines, _tile_h) in enumerate(row_items):
                left = PADDING + col_index * (col_w + gap)
                tile_color = blend(tile, accent_raw if col_index == 0 else cool, 0.17 if col_index == 0 else 0.14)
                if is_dark:
                    tile_color = blend(tile, accent_raw if col_index == 0 else cool, 0.26 if col_index == 0 else 0.20)
                _alpha_round_rect(
                    canvas,
                    ctx.pil,
                    (left, cursor, left + col_w - 1, cursor + row_h),
                    22,
                    fill=tile_color,
                    outline=blend(border, accent_raw if col_index == 0 else cool, 0.25),
                    width=1,
                )
                initial = (str(block.get("author") or "?")[:1] or "?")
                avatar_fill = accent_raw if col_index == 0 else cool
                avatar_ink = (255, 255, 255) if _luma(avatar_fill) < 190 else (22, 20, 26)
                draw.ellipse((left + 18, cursor + 18, left + 48, cursor + 48), fill=avatar_fill)
                draw_text(draw, (left + 33, cursor + 32), initial, font=comment_author_font, fill=avatar_ink, anchor="mm")
                if block.get("author"):
                    draw_text(draw, (left + 58, cursor + 32), _ellipsize(str(block["author"]), comment_author_font, col_w - 160), font=comment_author_font, fill=text, anchor="lm")
                if block.get("likes", 0) > 0:
                    likes_text = f"赞 {block['likes']}"
                    likes_w = comment_meta_font.getlength(likes_text)
                    draw_text(draw, (left + col_w - 18 - likes_w, cursor + 32), likes_text, font=comment_meta_font, fill=meta, anchor="lm")
                y = cursor + 56
                for line in lines:
                    draw_text(draw, (left + 20, y), line, font=comment_font, fill=sub if not is_dark else (210, 218, 232))
                    y += 42
            cursor += row_h
            if row_index < len(comment_rows) - 1:
                cursor += gap

    _mask_canvas(canvas, ctx.pil, 38)
    return _finish(canvas)
