"""Card style renderer: social."""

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
    _ellipsize,
    _finish,
    _heading_metrics,
    _heart_icon,
    _layout_chips,
    _mask_canvas,
    _paste_circle,
    _reply_icon,
    _share_icon,
    _wrap_train,
    blend,
    draw_text,
)


def _render_social(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    is_dark = ctx.is_dark
    if is_dark:
        surface = (15, 17, 22)
        text = (239, 242, 247)
        subtext = (194, 203, 219)
        meta = (134, 143, 162)
        divider = (44, 49, 60)
        tag = _accent_on(ctx.accent, True)
    else:
        surface = (255, 255, 255)
        text = (15, 20, 25)
        subtext = (52, 66, 80)
        meta = (108, 122, 138)
        divider = (231, 236, 240)
        tag = _accent_on(ctx.accent, False)

    title_font, title_lh = _heading_metrics(ctx, 35, 47)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(28, bold=True)
    handle_font = ctx.font(21)
    meta_font = ctx.font(22)
    tag_font = ctx.font(24, bold=True)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(25, bold=True)

    header_h = 76
    cover_full = None
    if ctx.show_cover and ctx.cover_bytes:
        cover_full = ctx.prepare_cover(ctx.cover_bytes, CARD_WIDTH)
    if cover_full is None and ctx.cover is not None and ctx.show_cover:
        cover_full = ctx.cover
    cover_h = cover_full.size[1] if cover_full is not None else 0

    tokens = [f"#{label.strip('#')}#" for label in ctx.chips]
    tag_rows = _layout_chips(tokens, tag_font, 0, 14, CONTENT_WIDTH)

    blocks = ctx.comment_blocks
    wrapped_comments: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped_comments.append((block, _wrap_train(raw, comment_font, CONTENT_WIDTH - 58, COMMENT_MAX_LINES)))

    height = header_h + cover_h + 20
    if ctx.title_lines:
        height += len(ctx.title_lines) * title_lh
    if ctx.desc_lines:
        height += 10 + len(ctx.desc_lines) * 47
    if tag_rows:
        height += 14 + len(tag_rows) * 38
    height += 16 + 48 + 1
    if wrapped_comments:
        height += 14
        for _block, lines in wrapped_comments:
            height += 50 + len(lines) * 42 + 16
    height += 24
    height = max(height, 200)

    canvas = Image.new("RGBA", (CARD_WIDTH, height), surface + (255,))
    draw = ImageDraw.Draw(canvas)

    # --- top account header (avatar / initial, author, handle, follow chip) ---
    cx, cy = PADDING + 23, header_h // 2
    if ctx.avatar is not None:
        _paste_circle(canvas, ctx.pil, ctx.avatar, PADDING, cy - ctx.avatar.size[1] // 2)
    else:
        initial = (ctx.author_text or ctx.platform or "?")[:1]
        draw.ellipse((cx - 22, cy - 22, cx + 22, cy + 22), fill=blend(surface, tag, 0.22))
        draw_text(draw, (cx, cy - 1), initial, font=ctx.font(24, bold=True), fill=tag, anchor="mm")
    follow_w, follow_h = 82, 36
    follow_x = PADDING + CONTENT_WIDTH - follow_w
    follow_y = cy - follow_h // 2
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (follow_x, follow_y, follow_x + follow_w, follow_y + follow_h),
        18,
        outline=tag,
        width=2,
    )
    draw_text(draw, (follow_x + follow_w / 2, follow_y + follow_h / 2), "关注", font=meta_font, fill=tag, anchor="mm")
    text_x = PADDING + 58 if ctx.avatar is not None else PADDING + 56
    top_name = _ellipsize(ctx.author_text or ctx.platform, author_font, follow_x - 16 - text_x)
    draw_text(draw, (text_x, cy - 12), top_name, font=author_font, fill=text, anchor="lm")
    handle = _ellipsize(f"@{ctx.platform} · 精选内容", handle_font, follow_x - 16 - text_x)
    draw_text(draw, (text_x, cy + 15), handle, font=handle_font, fill=meta, anchor="lm")

    cursor = header_h
    if cover_full is not None:
        canvas.paste(cover_full.convert("RGBA"), (0, cursor))
        cursor += cover_h
    cursor += 20

    if ctx.title_lines:
        for line in ctx.title_lines:
            draw_text(draw, (PADDING, cursor), line, font=title_font, fill=text)
            cursor += title_lh
    if ctx.desc_lines:
        cursor += 10
        for line in ctx.desc_lines:
            draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=subtext)
            cursor += 47
    if tag_rows:
        cursor += 14
        for row in tag_rows:
            x = PADDING
            for token, token_w in row:
                draw_text(draw, (x, cursor + 19), token, font=tag_font, fill=tag, anchor="lm")
                x += token_w + 14
            cursor += 38

    # --- action bar ---
    cursor += 16
    draw.line((PADDING, cursor, PADDING + CONTENT_WIDTH - 1, cursor), fill=divider, width=1)
    cursor += 1
    icon_y = cursor + 24
    total_likes = sum(int(b.get("likes") or 0) for b in blocks)
    _heart_icon(draw, PADDING + 12, icon_y - 1, 22, tag)
    draw_text(draw, (PADDING + 32, icon_y), f"{total_likes} 赞" if total_likes else "点赞", font=meta_font, fill=subtext, anchor="lm")
    _reply_icon(draw, PADDING + 142, icon_y, 21, meta)
    draw_text(draw, (PADDING + 164, icon_y), f"{len(blocks)} 评论" if blocks else "评论", font=meta_font, fill=subtext, anchor="lm")
    _share_icon(draw, PADDING + CONTENT_WIDTH - 78, icon_y, 20, meta)
    draw_text(draw, (PADDING + CONTENT_WIDTH - 58, icon_y), "分享", font=meta_font, fill=meta, anchor="lm")
    cursor += 48

    # --- comment threads ---
    if wrapped_comments:
        cursor += 14
        for index, (block, lines) in enumerate(wrapped_comments):
            draw.ellipse(
                (PADDING, cursor + 2, PADDING + 36, cursor + 38),
                fill=blend(surface, tag, 0.18 if not is_dark else 0.28),
            )
            initial = (str(block.get("author") or "?")[:1] or "?")
            draw_text(draw, (PADDING + 18, cursor + 21), initial, font=comment_author_font, fill=tag, anchor="mm")
            author_text = str(block.get("author") or "匿名")
            draw_text(
                draw,
                (PADDING + 48, cursor + 21),
                _ellipsize(author_text, comment_author_font, CONTENT_WIDTH - 190),
                font=comment_author_font,
                fill=text,
                anchor="lm",
            )
            if block.get("likes", 0) > 0:
                likes_text = f"赞 {block['likes']}"
                likes_w = meta_font.getlength(likes_text)
                draw_text(draw, (PADDING + CONTENT_WIDTH - likes_w, cursor + 21), likes_text, font=meta_font, fill=meta, anchor="lm")
            y = cursor + 50
            for line in lines:
                draw_text(draw, (PADDING + 48, y), line, font=comment_font, fill=subtext)
                y += 42
            cursor = y + 16
            if index < len(wrapped_comments) - 1:
                draw.line((PADDING + 48, cursor - 8, PADDING + CONTENT_WIDTH - 1, cursor - 8), fill=divider, width=1)

    _mask_canvas(canvas, ctx.pil, 26)
    return _finish(canvas)
