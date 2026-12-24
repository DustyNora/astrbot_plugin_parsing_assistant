"""Card style renderer: editorial."""

from __future__ import annotations

from typing import Any

from ._shared import (
    CARD_WIDTH,
    COMMENT_MAX_LINES,
    CONTENT_WIDTH,
    CardContext,
    DESC_MAX_LINES,
    PADDING,
    _accent_on,
    _ellipsize,
    _finish,
    _flow_rows,
    _heading_metrics,
    _luma,
    _mask_canvas,
    _paste_rounded,
    _refit_lines,
    _vgradient,
    _wrap_train,
    blend,
    draw_text,
)


def _render_editorial(ctx: CardContext) -> bytes:
    Image, ImageDraw, _ = ctx.pil
    is_dark = ctx.is_dark
    accent = _accent_on(ctx.accent, is_dark)
    if is_dark:
        paper_top = (27, 27, 28)
        paper_bottom = (20, 20, 21)
        ink = (244, 241, 233)
        muted = (198, 192, 179)
        rule = (74, 70, 64)
    else:
        paper_top = (250, 247, 240)
        paper_bottom = (242, 237, 226)
        ink = (23, 22, 20)
        muted = (72, 66, 58)
        rule = (196, 188, 172)

    title_font, title_lh = _heading_metrics(ctx, 42, 56)
    desc_font = ctx.font(30, body=True)
    author_font = ctx.font(24, bold=True)
    masthead_font = ctx.font(56, bold=True)
    meta_font = ctx.font(20)
    small_font = ctx.font(18)
    quote_font = ctx.font(30, body=True)
    quote_author_font = ctx.font(24, bold=True)

    blocks = ctx.comment_blocks
    wrapped: list[tuple[dict[str, Any], list[str]]] = []
    for block in blocks:
        raw = str(block.get("text") or "".join(block.get("lines", [])))
        wrapped.append((block, _wrap_train(raw, quote_font, CONTENT_WIDTH - 86, COMMENT_MAX_LINES)))
    chip_rows = _flow_rows([str(c).strip() for c in ctx.chips if str(c).strip()], meta_font, "   ·   ", CONTENT_WIDTH)
    title_lines = _refit_lines(ctx.title_lines, title_font, CONTENT_WIDTH, 8, ctx.title_raw or None)
    desc_lines = _refit_lines(ctx.desc_lines, desc_font, CONTENT_WIDTH, DESC_MAX_LINES, ctx.desc_raw or None)
    cover_h = ctx.cover.size[1] if ctx.cover is not None else 0

    # Measure with the exact cursor steps used below so long content never
    # leaves dead space or collides with the footer rule.
    height = 34 + 22 + 12 + 64 + 36
    if cover_h:
        height += 14 + cover_h + 6 + 22
    elif title_lines:
        height += 14
    if title_lines:
        height += len(title_lines) * title_lh + 16 + 20
    if desc_lines:
        height += len(desc_lines) * 47 + 12
    if chip_rows:
        height += len(chip_rows) * 34 + 10
    if wrapped:
        height += 10 + 34
        for _b, lines in wrapped:
            height += len(lines) * 42 + 34
        height += max(0, len(wrapped) - 1) * 18
    height = max(height + 20 + 34, 220)

    canvas = _vgradient(ctx.pil, (CARD_WIDTH, height), [paper_top, paper_bottom])
    draw = ImageDraw.Draw(canvas)
    # outer editorial double rule
    draw.rectangle((16, 16, CARD_WIDTH - 17, height - 17), outline=rule, width=1)
    draw.rectangle((24, 24, CARD_WIDTH - 25, height - 25), outline=rule, width=1)

    cursor = 34
    # top running head
    draw_text(draw, (PADDING, cursor + 10), "VOL. 01", font=small_font, fill=accent, anchor="lm")
    draw_text(draw, (CARD_WIDTH // 2, cursor + 10), "今日精选 · 深度阅读", font=small_font, fill=muted, anchor="mm")
    draw_text(draw, (CARD_WIDTH - PADDING - 12, cursor + 10), "NO. 001", font=small_font, fill=muted, anchor="rm")
    cursor += 22
    draw.line((PADDING, cursor, CARD_WIDTH - PADDING - 12, cursor), fill=ink, width=2)
    cursor += 12

    # masthead: giant platform name
    masthead = _ellipsize(ctx.platform, masthead_font, CONTENT_WIDTH - 130)
    draw_text(draw, (PADDING, cursor), masthead, font=masthead_font, fill=ink)
    # oversized decorative quote mark on the right
    draw_text(draw, (CARD_WIDTH - PADDING - 16, cursor - 6), "“", font=ctx.font(88, bold=True), fill=accent if not is_dark else blend(accent, paper_top, 0.20), anchor="ra")
    cursor += 64
    draw.line((PADDING, cursor, CARD_WIDTH - PADDING - 12, cursor), fill=rule, width=1)
    # byline row
    byline = ("BY  " + ctx.author_text) if ctx.author_text else "SPECIAL ISSUE"
    draw_text(draw, (PADDING, cursor + 18), _ellipsize(byline, author_font, CONTENT_WIDTH - 60), font=author_font, fill=accent if not is_dark else ink, anchor="lm")
    draw_text(draw, (CARD_WIDTH - PADDING - 12, cursor + 18), "FEATURE", font=small_font, fill=muted, anchor="rm")
    cursor += 36
    draw.line((PADDING, cursor, CARD_WIDTH - PADDING - 12, cursor), fill=rule, width=1)

    if cover_h and ctx.cover is not None:
        cursor += 14
        _paste_rounded(canvas, ctx.pil, ctx.cover, PADDING, cursor, 2)
        draw.rectangle((PADDING, cursor, PADDING + ctx.cover.size[0] - 1, cursor + cover_h - 1), outline=ink, width=1)
        cursor += cover_h + 6
        draw_text(draw, (CARD_WIDTH - PADDING - 12, cursor + 10), f"图 / {ctx.platform}", font=small_font, fill=muted, anchor="rm")
        cursor += 22
    elif title_lines:
        cursor += 14

    if title_lines:
        for line in title_lines:
            draw_text(draw, (PADDING, cursor), line, font=title_font, fill=ink)
            cursor += title_lh
        cursor += 16
        draw.rectangle((PADDING, cursor, PADDING + 84, cursor + 4), fill=accent)
        cursor += 20
    if desc_lines:
        for line in desc_lines:
            draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=muted if not is_dark else (206, 199, 186))
            cursor += 47
        cursor += 12
    if chip_rows:
        for row in chip_rows:
            draw_text(draw, (PADDING, cursor + 15), row, font=meta_font, fill=accent if _luma(accent) < 205 else muted, anchor="lm")
            cursor += 34
        cursor += 10

    if wrapped:
        cursor += 10
        draw_text(draw, (PADDING, cursor), "热评", font=ctx.font(21, bold=True), fill=accent if _luma(accent) < 205 else ink)
        draw.line((PADDING + 70, cursor + 12, CARD_WIDTH - PADDING - 12, cursor + 12), fill=rule, width=1)
        cursor += 34
        for index, (block, lines) in enumerate(wrapped):
            draw_text(draw, (PADDING + 4, cursor - 10), "“", font=ctx.font(54, bold=True), fill=accent)
            text_x = PADDING + 52
            for line in lines:
                draw_text(draw, (text_x, cursor), line, font=quote_font, fill=ink)
                cursor += 42
            meta_parts = []
            if block.get("author"):
                meta_parts.append("— " + str(block["author"]))
            if block.get("likes", 0) > 0:
                meta_parts.append(f"赞 {block['likes']}")
            if meta_parts:
                draw_text(draw, (text_x, cursor + 2), _ellipsize("   ".join(meta_parts), quote_author_font, CONTENT_WIDTH - 120), font=quote_author_font, fill=muted)
            cursor += 34
            if index < len(wrapped) - 1:
                draw.line((text_x, cursor, CARD_WIDTH - PADDING - 12, cursor), fill=rule, width=1)
                cursor += 18

    footer_y = height - 34
    draw.line((PADDING, footer_y, CARD_WIDTH - PADDING - 12, footer_y), fill=rule, width=1)
    draw_text(draw, (CARD_WIDTH // 2, footer_y + 17), "—  02  —", font=small_font, fill=muted, anchor="mm")

    _mask_canvas(canvas, ctx.pil, 10)
    return _finish(canvas)
