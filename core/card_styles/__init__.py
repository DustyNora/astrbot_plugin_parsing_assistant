"""Alternative visual styles for the info card renderer.

Each style lives in its own module and draws the same prepared content
(cover / avatar / title / description / chips / hot comments) with its own
layout and palette. Shared geometry, painting primitives and layout helpers
are defined in :mod:`._shared`.
"""

from __future__ import annotations

from typing import Callable

from ._shared import (
    CARD_WIDTH,
    CARD_STYLES,
    CONTENT_WIDTH,
    DEFAULT_CARD_STYLE,
    DESC_MAX_LINES,
    BODY_MAX_LINES,
    COMMENT_MAX_LINES,
    LEGACY_STYLE_ALIASES,
    PADDING,
    STYLE_AURORA,
    STYLE_BENTO,
    STYLE_EDITORIAL,
    STYLE_FROSTED,
    STYLE_GLASS,
    STYLE_NEON,
    STYLE_POSTER,
    STYLE_SOCIAL,
    STYLE_TERMINAL,
    STYLE_TICKET,
    STYLE_VINYL,
    CardContext,
    _accent_on,
    _alpha_round_rect,
    _comment_panel_height,
    _contrast_ratio,
    _refit_lines,
    _wrap_train,
    normalize_style,
)
from .aurora import _render_aurora
from .bento import _render_bento
from .editorial import _render_editorial
from .frosted import _render_frosted
from .neon import _render_neon
from .poster import _render_poster
from .social import _render_social
from .terminal import _render_terminal
from .ticket import _render_ticket
from .vinyl import _render_vinyl

_RENDERERS: dict[str, Callable[[CardContext], bytes]] = {
    STYLE_FROSTED: _render_frosted,
    STYLE_SOCIAL: _render_social,
    STYLE_NEON: _render_neon,
    STYLE_POSTER: _render_poster,
    STYLE_TERMINAL: _render_terminal,
    STYLE_EDITORIAL: _render_editorial,
    STYLE_BENTO: _render_bento,
    STYLE_AURORA: _render_aurora,
    STYLE_TICKET: _render_ticket,
    STYLE_VINYL: _render_vinyl,
}

__all__ = [
    "CARD_WIDTH", "CARD_STYLES", "CONTENT_WIDTH", "DEFAULT_CARD_STYLE",
    "DESC_MAX_LINES", "BODY_MAX_LINES", "COMMENT_MAX_LINES", "LEGACY_STYLE_ALIASES",
    "PADDING", "STYLE_AURORA", "STYLE_BENTO", "STYLE_EDITORIAL", "STYLE_FROSTED",
    "STYLE_GLASS", "STYLE_NEON", "STYLE_POSTER", "STYLE_SOCIAL", "STYLE_TERMINAL",
    "STYLE_TICKET", "STYLE_VINYL", "CardContext", "normalize_style", "render_styled_card",
]


def render_styled_card(style: str, ctx: CardContext) -> bytes | None:
    renderer = _RENDERERS.get(style)
    if renderer is None:
        return None
    return renderer(ctx)
