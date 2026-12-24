"""Card style renderer: vinyl."""

from __future__ import annotations

from typing import Any

from ._shared import (
    BODY_MAX_LINES,
    CARD_WIDTH,
    COMMENT_MAX_LINES,
    CONTENT_WIDTH,
    CardContext,
    DESC_MAX_LINES,
    PADDING,
    _accent_on,
    _alpha_round_rect,
    _alpha_squircle_rect,
    _compose_background,
    _ellipsize,
    _finish,
    _heading_metrics,
    _layout_chips,
    _luma,
    _mask_canvas,
    _paste_circle,
    _paste_rounded,
    _refit_lines,
    _vgradient,
    _wrap_train,
    blend,
    draw_text,
    lighten,
)


def _render_vinyl(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    is_dark = ctx.is_dark
    accent_raw = ctx.accent
    if _luma(accent_raw) > 205:
        accent_raw = blend(accent_raw, (31, 22, 18), 0.28)
    if _luma(accent_raw) < 55:
        accent_raw = lighten(accent_raw, 0.24)
    accent = _accent_on(accent_raw, is_dark)
    if is_dark:
        bg_top, bg_bottom = (24, 21, 26), (12, 10, 14)
        ink, subtext, muted = (246, 239, 226), (214, 205, 190), (158, 147, 134)
        rule = (72, 62, 56)
        vinyl_base, vinyl_g1, vinyl_g2, vinyl_hi = (14, 13, 15), (50, 46, 48), (31, 28, 31), (98, 91, 84)
        sleeve_border = (60, 52, 48)
    else:
        bg_top, bg_bottom = (250, 245, 235), (238, 228, 210)
        ink, subtext, muted = (34, 27, 22), (66, 53, 41), (112, 94, 75)
        rule = (208, 194, 170)
        vinyl_base, vinyl_g1, vinyl_g2, vinyl_hi = (18, 17, 19), (56, 52, 54), (34, 31, 34), (124, 118, 112)
        sleeve_border = (206, 192, 169)
    pill_ink = (255, 255, 255) if _luma(accent_raw) < 185 else (24, 18, 14)

    title_font, title_lh = _heading_metrics(ctx, 30, 38)
    body_font = ctx.font(32, bold=True)
    desc_font = ctx.font(30, body=True)
    artist_font = ctx.font(22, bold=True)
    pill_font = ctx.font(21, bold=True)
    meta_font = ctx.font(19)
    small_font = ctx.font(17)
    chip_font = ctx.font(20, bold=True)
    comment_font = ctx.font(27, body=True)
    comment_author_font = ctx.font(25, bold=True)
    track_font = ctx.font(24, bold=True)

    top_y = PADDING
    header_h = 26
    hero_y = top_y + header_h + 14
    HERO = 232
    DISC_R = 92
    disc_cx = PADDING + HERO + 24
    disc_cy = hero_y + HERO // 2
    right_x = disc_cx + DISC_R + 18
    right_w = CARD_WIDTH - PADDING - right_x

    title_lines = [] if ctx.body_only else _refit_lines(ctx.title_lines, title_font, right_w, 4, ctx.title_raw or None)
    body_lines = _refit_lines(ctx.title_lines, body_font, CONTENT_WIDTH, BODY_MAX_LINES, ctx.title_raw or None) if ctx.body_only else []
    desc_lines = [] if ctx.body_only else _refit_lines(ctx.desc_lines, desc_font, CONTENT_WIDTH, DESC_MAX_LINES, ctx.desc_raw or None)
    chip_rows = _layout_chips(ctx.chips, chip_font, 15, 10, CONTENT_WIDTH)

    blocks = ctx.comment_blocks
    wrapped: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped.append((block, _wrap_train(raw, comment_font, CONTENT_WIDTH - 74, COMMENT_MAX_LINES)))

    content_bottom = hero_y + HERO
    if body_lines:
        content_bottom += 24 + len(body_lines) * 46
    if desc_lines:
        content_bottom += 24 + len(desc_lines) * 47
    if chip_rows:
        content_bottom += 18 + len(chip_rows) * 38 + (len(chip_rows) - 1) * 10
    if wrapped:
        content_bottom += 18 + 34
        for _b, lines in wrapped:
            content_bottom += 56 + len(lines) * 42
    footer_y = content_bottom + 20
    height = max(footer_y + 52, 320)

    canvas = _compose_background(
        ctx.pil,
        CARD_WIDTH,
        height,
        [bg_top, bg_bottom],
        [
            (accent_raw, 0.92, 0.04, 520, 0.15 if not is_dark else 0.24),
            ((255, 255, 255), 0.08, 0.94, 440, 0.08 if not is_dark else 0.10),
        ],
    )
    draw = ImageDraw.Draw(canvas)
    # faint concentric grooves bleeding in from the right edge
    faint = blend(bg_bottom, ink, 0.06)
    for groove_r in (160, 212, 264):
        draw.ellipse(
            (
                CARD_WIDTH - 36 - groove_r,
                hero_y + 20 - groove_r,
                CARD_WIDTH - 36 + groove_r,
                hero_y + 20 + groove_r,
            ),
            outline=faint,
            width=1,
        )

    # top sleeve header
    draw.ellipse((PADDING, top_y + 3, PADDING + 16, top_y + 19), fill=accent_raw)
    draw.ellipse((PADDING + 6, top_y + 9, PADDING + 10, top_y + 13), fill=bg_top)
    draw_text(
        draw,
        (PADDING + 26, top_y + 12),
        "SIDE A  ·  33⅓ RPM  ·  HI-FI STEREO",
        font=small_font,
        fill=muted,
        anchor="lm",
    )
    draw_text(draw, (CARD_WIDTH - PADDING, top_y + 12), "CAT. NO. PA-001", font=small_font, fill=muted, anchor="rm")
    draw.line((PADDING, top_y + header_h + 3, CARD_WIDTH - PADDING, top_y + header_h + 3), fill=rule, width=1)

    # vinyl record peeking out from behind the sleeve
    draw.ellipse(
        (disc_cx - DISC_R + 4, disc_cy - DISC_R + 7, disc_cx + DISC_R + 4, disc_cy + DISC_R + 7),
        fill=blend(bg_bottom, (0, 0, 0), 0.20),
    )
    draw.ellipse((disc_cx - DISC_R, disc_cy - DISC_R, disc_cx + DISC_R, disc_cy + DISC_R), fill=vinyl_base, outline=vinyl_hi, width=2)
    for idx, groove_r in enumerate((86, 78, 70, 62, 54, 46, 38, 30)):
        draw.ellipse(
            (disc_cx - groove_r, disc_cy - groove_r, disc_cx + groove_r, disc_cy + groove_r),
            outline=vinyl_g1 if idx % 2 == 0 else vinyl_g2,
            width=1,
        )
    draw.arc(
        (disc_cx - 80, disc_cy - 80, disc_cx + 80, disc_cy + 80),
        start=203,
        end=252,
        fill=vinyl_hi,
        width=2,
    )
    draw.ellipse((disc_cx - 42, disc_cy - 42, disc_cx + 42, disc_cy + 42), fill=accent_raw)
    draw.ellipse((disc_cx - 34, disc_cy - 34, disc_cx + 34, disc_cy + 34), outline=blend(accent_raw, (255, 255, 255), 0.50), width=1)
    label_ink = pill_ink
    draw_text(draw, (disc_cx, disc_cy - 18), "SIDE A", font=ctx.font(11, bold=True), fill=label_ink, anchor="mm")
    draw.ellipse((disc_cx - 5, disc_cy - 5, disc_cx + 5, disc_cy + 5), fill=bg_top)

    # square album sleeve / cover
    cover_sq = None
    if ctx.show_cover and ctx.cover is not None:
        cw, ch = ctx.cover.size
        side = min(cw, ch)
        left = (cw - side) // 2
        top = (ch - side) // 2
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        cover_sq = ctx.cover.crop((left, top, left + side, top + side)).resize((HERO, HERO), resample)

    _alpha_round_rect(
        canvas,
        ctx.pil,
        (PADDING + 4, hero_y + 7, PADDING + HERO + 5, hero_y + HERO + 8),
        12,
        fill=blend(bg_bottom, (0, 0, 0), 0.18),
    )
    if cover_sq is not None:
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING - 4, hero_y - 4, PADDING + HERO + 3, hero_y + HERO + 3),
            12,
            fill=blend(bg_top, (255, 255, 255), 0.45) if not is_dark else (38, 34, 40),
            outline=sleeve_border,
            width=1,
        )
        _paste_rounded(canvas, ctx.pil, cover_sq, PADDING, hero_y, 8)
        cover_sq.close()
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING, hero_y, PADDING + HERO - 1, hero_y + HERO - 1),
            8,
            outline=blend(sleeve_border, ink, 0.30),
            width=1,
        )
    else:
        art = _vgradient(
            ctx.pil,
            (HERO, HERO),
            [lighten(accent_raw, 0.10), accent_raw, blend(accent_raw, (18, 12, 22), 0.56)],
        )
        adraw = ImageDraw.Draw(art)
        adraw.ellipse((-70, HERO - 150, 150, HERO + 70), fill=blend(accent_raw, (255, 255, 255), 0.16))
        adraw.ellipse((HERO - 150, -70, HERO + 70, 150), fill=blend(accent_raw, (255, 255, 255), 0.10))
        adraw.ellipse((HERO - 150, -70, HERO + 70, 150), outline=blend(accent_raw, (255, 255, 255), 0.45), width=3)
        adraw.ellipse(
            (HERO // 2 - 98, HERO // 2 - 98, HERO // 2 + 98, HERO // 2 + 98),
            outline=blend(accent_raw, (255, 255, 255), 0.34),
            width=2,
        )
        adraw.ellipse(
            (HERO // 2 - 72, HERO // 2 - 72, HERO // 2 + 72, HERO // 2 + 72),
            outline=blend(accent_raw, (255, 255, 255), 0.24),
            width=1,
        )
        adraw.polygon(
            [(0, HERO * 0.62), (HERO * 0.62, 0), (HERO * 0.80, 0), (0, HERO * 0.80)],
            fill=blend(accent_raw, (255, 255, 255), 0.11),
        )
        _paste_rounded(canvas, ctx.pil, art, PADDING, hero_y, 8)
        art.close()
        icon_tint = (255, 255, 255) if _luma(blend(accent_raw, (255, 255, 255), 0.05)) < 190 else (28, 22, 18)
        art_icon = ctx.icon(92, icon_tint)
        if art_icon is not None:
            canvas.paste(
                art_icon,
                (PADDING + HERO // 2 - art_icon.size[0] // 2, hero_y + HERO // 2 - art_icon.size[1] // 2),
                art_icon,
            )
        else:
            draw_text(
                draw,
                (PADDING + HERO // 2, hero_y + HERO // 2),
                (ctx.platform or "?")[:1],
                font=ctx.font(106, bold=True),
                fill=icon_tint,
                anchor="mm",
            )
        draw_text(draw, (PADDING + 16, hero_y + HERO - 20), "PA · LP", font=ctx.font(15, bold=True), fill=icon_tint, anchor="lm")
        draw_text(draw, (PADDING + HERO - 16, hero_y + HERO - 20), "33⅓", font=ctx.font(15, bold=True), fill=icon_tint, anchor="rm")
        _alpha_squircle_rect(
            canvas,
            ctx.pil,
            (PADDING, hero_y, PADDING + HERO - 1, hero_y + HERO - 1),
            8,
            outline=blend(sleeve_border, ink, 0.30),
            width=1,
        )

    # right column: label sticker, title / body-only note, artist row
    platform_icon = ctx.icon(20, pill_ink)
    icon_room = 24 if platform_icon is not None else 0
    platform_name = _ellipsize(ctx.platform, pill_font, right_w - 44 - icon_room)
    pill_w = min(right_w, int(14 + icon_room + pill_font.getlength(platform_name) + 16))
    pill_top = hero_y + 4
    _alpha_round_rect(
        canvas,
        ctx.pil,
        (right_x, pill_top, right_x + pill_w, pill_top + 34),
        17,
        fill=accent_raw,
    )
    if platform_icon is not None:
        canvas.paste(platform_icon, (right_x + 13, pill_top + 7), platform_icon)
    draw_text(
        draw,
        (right_x + 14 + icon_room, pill_top + 17),
        platform_name,
        font=pill_font,
        fill=pill_ink,
        anchor="lm",
    )

    title_cursor = hero_y + 46
    if ctx.body_only:
        draw_text(draw, (right_x, hero_y + 66), "NOTE", font=ctx.font(20, bold=True), fill=accent)
        draw_text(draw, (right_x, hero_y + 100), "随记 · 一页心情", font=ctx.font(24), fill=subtext)
    else:
        for line in title_lines:
            draw_text(draw, (right_x, title_cursor), line, font=title_font, fill=ink)
            title_cursor += title_lh

    artist_y = hero_y + HERO - 32
    if ctx.author_text:
        lead = 50
        if ctx.avatar is not None:
            _paste_circle(canvas, ctx.pil, ctx.avatar, right_x, artist_y - ctx.avatar.size[1] // 2)
            lead = 58
        else:
            initial = (ctx.author_text or ctx.platform or "?")[:1]
            draw.ellipse((right_x, artist_y - 19, right_x + 38, artist_y + 19), fill=blend(bg_top, accent_raw, 0.24))
            draw_text(draw, (right_x + 19, artist_y - 1), initial, font=ctx.font(20, bold=True), fill=accent, anchor="mm")
        draw_text(
            draw,
            (right_x + lead, artist_y),
            _ellipsize(ctx.author_text, artist_font, right_w - lead - 70),
            font=artist_font,
            fill=ink,
            anchor="lm",
        )
        draw_text(draw, (right_x + right_w, artist_y + 1), "ARTIST", font=small_font, fill=muted, anchor="rm")

    cursor = hero_y + HERO

    if body_lines:
        cursor += 24
        for line in body_lines:
            draw_text(draw, (PADDING, cursor), line, font=body_font, fill=ink)
            cursor += 46

    if desc_lines:
        cursor += 24
        for line in desc_lines:
            draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=subtext)
            cursor += 47

    if chip_rows:
        cursor += 18
        for row_index, row in enumerate(chip_rows):
            x = PADDING
            for label_text, chip_w in row:
                _alpha_round_rect(
                    canvas,
                    ctx.pil,
                    (x, cursor, x + chip_w, cursor + 38),
                    12,
                    fill=blend(bg_top, accent_raw, 0.13 if not is_dark else 0.22),
                    outline=blend(bg_top, accent_raw, 0.40),
                    width=1,
                )
                draw_text(draw, (x + 15, cursor + 19), label_text, font=chip_font, fill=accent, anchor="lm")
                x += chip_w + 10
            cursor += 38
            if row_index < len(chip_rows) - 1:
                cursor += 10

    if wrapped:
        cursor += 18
        draw.ellipse((PADDING, cursor + 6, PADDING + 16, cursor + 22), fill=accent_raw)
        draw.ellipse((PADDING + 6, cursor + 12, PADDING + 10, cursor + 16), fill=bg_top)
        draw_text(draw, (PADDING + 24, cursor + 14), "TRACKLIST · 热评", font=ctx.font(21, bold=True), fill=accent, anchor="lm")
        draw_text(draw, (CARD_WIDTH - PADDING, cursor + 14), "SIDE A", font=small_font, fill=muted, anchor="rm")
        cursor += 34
        for index, (block, lines) in enumerate(wrapped):
            row_top = cursor
            draw.line((PADDING, row_top, CARD_WIDTH - PADDING, row_top), fill=rule, width=1)
            header_y = row_top + 26
            draw_text(draw, (PADDING, header_y), f"A{index + 1}", font=track_font, fill=accent, anchor="lm")
            if block.get("author"):
                draw_text(
                    draw,
                    (PADDING + 54, header_y),
                    _ellipsize(str(block["author"]), comment_author_font, CONTENT_WIDTH - 54 - 150),
                    font=comment_author_font,
                    fill=ink,
                    anchor="lm",
                )
            if block.get("likes", 0) > 0:
                likes_text = f"赞 {block['likes']}"
                likes_w = meta_font.getlength(likes_text)
                draw_text(draw, (CARD_WIDTH - PADDING - likes_w, header_y), likes_text, font=meta_font, fill=muted, anchor="lm")
            y = row_top + 52
            for line in lines:
                draw_text(draw, (PADDING + 54, y), line, font=comment_font, fill=subtext)
                y += 42
            cursor = row_top + 56 + len(lines) * 42

    line_color = blend(bg_bottom, ink, 0.22)
    draw.line((PADDING, footer_y, CARD_WIDTH - PADDING, footer_y), fill=line_color, width=1)
    draw_text(draw, (PADDING, footer_y + 22), "SIDE A  ·  33⅓ RPM  ·  STEREO", font=small_font, fill=muted, anchor="lm")
    draw_text(draw, (CARD_WIDTH - PADDING, footer_y + 22), "PA RECORDS · LP", font=small_font, fill=muted, anchor="rm")

    _alpha_round_rect(
        canvas,
        ctx.pil,
        (10, 10, CARD_WIDTH - 11, height - 11),
        24,
        outline=blend(bg_bottom, ink, 0.17),
        width=2,
    )
    _mask_canvas(canvas, ctx.pil, 26)
    return _finish(canvas)
