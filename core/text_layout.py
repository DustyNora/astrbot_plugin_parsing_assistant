"""Unicode-aware text measurement, wrapping and font fallback for Pillow cards.

CJK fonts cover Chinese / Latin well but miss many kaomoji symbols, dingbats
and emoji, which Pillow silently renders as ``.notdef`` tofu boxes.  The
``TextFont`` wrapper keeps the primary font for every covered glyph (so the
existing card pixels stay identical) and only falls back to symbol / emoji
fonts for code points the primary font does not contain.
"""

from __future__ import annotations

import bisect
import re
import struct
import unicodedata
from pathlib import Path
from typing import Any

from . import emoji_assets
from .emoji_compat import PLATFORM_EMOJI_PREFIX, apple_emoji_token, lookup_emoji

try:  # pragma: no cover - depends on Pillow availability
    from PIL import ImageFont

    _PIL_OK = True
except Exception:  # pragma: no cover
    ImageFont = None  # type: ignore[assignment]
    _PIL_OK = False

_MISSING_PROBE = "\U0010ffff"
# Inline platform emoji shortcodes such as ``[笑哭R]`` / ``[doge]`` are kept
# whole while measuring, wrapping and drawing so a line break never splits one
# in half and official emoji bitmaps can be pasted inline.
_EMOJI_TOKEN_SPLIT_RE = re.compile(r"(\[[^\[\]\r\n]{1,24}\])")
# Sentinel font index for an inline official emoji bitmap segment.
_EMOJI_IMAGE_INDEX = -1
_CMAP_CACHE: dict[tuple[str, int, int], tuple[tuple[int, int], ...] | None] = {}
_RESOLVED_PATH_CACHE: dict[str, str] = {}


def canonical_font_path(path: Any) -> str:
    """Resolve a font path once; Windows ``realpath`` calls are expensive."""
    key = str(path)
    cached = _RESOLVED_PATH_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        resolved = str(Path(key).resolve())
    except Exception:
        resolved = key
    if len(_RESOLVED_PATH_CACHE) >= 256:
        _RESOLVED_PATH_CACHE.clear()
    _RESOLVED_PATH_CACHE[key] = resolved
    return resolved
# Decorative characters popular on social profiles that common symbol fonts miss.
# Used only when no installed face covers the original code point.
_FALLBACK_SUBSTITUTIONS: dict[str, str] = {
    "\U0001065A": "♡",  # LINEAR A SIGN A306, widely used as a ribbon/heart accent
}


def _read_sfnt_table(path: str, target_tag: bytes) -> bytes | None:
    try:
        with open(path, "rb") as handle:
            header = handle.read(12)
            if len(header) < 12:
                return None
            sfnt, num_tables = struct.unpack_from(">IH", header, 0)
            if sfnt == 0x74746366:  # 'ttcf' collection: out of scope, use mask fallback
                return None
            for _ in range(min(num_tables, 512)):
                record = handle.read(16)
                if len(record) < 16:
                    return None
                tag, _checksum, offset, length = struct.unpack(">4sIII", record)
                if tag == target_tag:
                    handle.seek(offset)
                    return handle.read(length)
    except OSError:
        return None
    return None


def _merge_codepoint_ranges(ranges: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    if not ranges:
        return ()
    ranges.sort()
    merged: list[tuple[int, int]] = []
    for start, end in ranges:
        if end < start:
            continue
        if merged and start <= merged[-1][1] + 1:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return tuple(merged)


def _parse_cmap_ranges(cmap: bytes | None) -> tuple[tuple[int, int], ...] | None:
    if not cmap or len(cmap) < 4:
        return None
    try:
        num_tables = struct.unpack_from(">H", cmap, 2)[0]
        offsets: list[int] = []
        for index in range(min(num_tables, 64)):
            record = 4 + index * 8
            if record + 8 > len(cmap):
                break
            _platform, _encoding, offset = struct.unpack_from(">HHI", cmap, record)
            if offset not in offsets and offset + 4 <= len(cmap):
                offsets.append(offset)
        ranges: list[tuple[int, int]] = []
        parsed_any = False
        for offset in offsets:
            fmt = struct.unpack_from(">H", cmap, offset)[0]
            if fmt == 12 and offset + 16 <= len(cmap):
                n_groups = struct.unpack_from(">I", cmap, offset + 12)[0]
                pos = offset + 16
                for _ in range(min(n_groups, 200000)):
                    if pos + 12 > len(cmap):
                        break
                    start, end, glyph_id = struct.unpack_from(">III", cmap, pos)
                    pos += 12
                    if glyph_id == 0:
                        start += 1
                    if start <= end and start <= 0x10FFFF:
                        ranges.append((start, min(end, 0x10FFFF)))
                parsed_any = True
            elif fmt == 4 and offset + 14 <= len(cmap):
                seg_count = struct.unpack_from(">H", cmap, offset + 6)[0] // 2
                if seg_count <= 0:
                    continue
                end_pos = offset + 14
                start_pos = end_pos + seg_count * 2 + 2
                delta_pos = start_pos + seg_count * 2
                range_pos = delta_pos + seg_count * 2
                if range_pos + seg_count * 2 > len(cmap):
                    continue
                for index in range(seg_count):
                    end_code = struct.unpack_from(">H", cmap, end_pos + index * 2)[0]
                    start_code = struct.unpack_from(">H", cmap, start_pos + index * 2)[0]
                    delta = struct.unpack_from(">H", cmap, delta_pos + index * 2)[0]
                    range_offset = struct.unpack_from(">H", cmap, range_pos + index * 2)[0]
                    if start_code == 0xFFFF or end_code == 0xFFFF:
                        continue
                    if start_code > end_code:
                        continue
                    if range_offset == 0:
                        if ((start_code + delta) & 0xFFFF) == 0:
                            start_code += 1
                        if start_code <= end_code:
                            ranges.append((start_code, end_code))
                    else:
                        for cp in range(start_code, end_code + 1):
                            glyph_pos = range_pos + index * 2 + range_offset + (cp - start_code) * 2
                            if glyph_pos + 2 > len(cmap):
                                continue
                            gid = struct.unpack_from(">H", cmap, glyph_pos)[0]
                            if gid != 0:
                                ranges.append((cp, cp))
                parsed_any = True
        if not parsed_any:
            return None
        return _merge_codepoint_ranges(ranges)
    except Exception:
        return None


def cmap_ranges_for_path(path: Any) -> tuple[tuple[int, int], ...] | None:
    """Parse a TrueType/OpenType cmap into merged Unicode coverage ranges."""
    try:
        resolved = canonical_font_path(path)
        stat = Path(resolved).stat()
        key = (resolved, int(stat.st_size), int(stat.st_mtime_ns))
    except Exception:
        resolved = str(path)
        key = (resolved, 0, 0)
    if key in _CMAP_CACHE:
        return _CMAP_CACHE[key]
    ranges = _parse_cmap_ranges(_read_sfnt_table(resolved, b"cmap"))
    if len(_CMAP_CACHE) > 64:
        _CMAP_CACHE.clear()
    _CMAP_CACHE[key] = ranges
    return ranges


def cmap_covers(ranges: tuple[tuple[int, int], ...] | None, codepoint: int) -> bool | None:
    if ranges is None:
        return None
    if not ranges:
        return False
    # Store starts alongside ranges by bisecting tuples directly.
    probe = (codepoint, 0x110000)
    index = bisect.bisect_right(ranges, probe) - 1
    return index >= 0 and codepoint <= ranges[index][1]


_CJK_PROBES = ("中", "文", "字", "一")


def font_covers_cjk(path: Any) -> bool | None:
    """Return whether a font file provides CJK ideographs.

    ``None`` means coverage could not be determined from the cmap (e.g. TTC
    collections or unreadable tables); callers should treat it as plausible
    rather than rejecting system fonts.
    """
    ranges = cmap_ranges_for_path(path)
    if ranges is None:
        return None
    return any(cmap_covers(ranges, ord(ch)) for ch in _CJK_PROBES)


def _is_default_ignorable(ch: str) -> bool:
    cp = ord(ch)
    if cp == 0x200D or cp == 0x200C:  # ZWJ / ZWNJ
        return True
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:  # variation selectors
        return True
    if 0xE0000 <= cp <= 0xE007F:  # tag characters
        return True
    return False


def _is_extend(ch: str) -> bool:
    cp = ord(ch)
    if _is_default_ignorable(ch):
        return True
    if 0x1F3FB <= cp <= 0x1F3FF:  # emoji skin tone modifiers
        return True
    if 0x1F9B0 <= cp <= 0x1F9B3:  # emoji hair components
        return True
    if cp == 0x20E3:  # combining enclosing keycap
        return True
    return unicodedata.category(ch) in ("Mn", "Mc", "Me")


def grapheme_clusters(text: str) -> list[str]:
    """Split text into user-perceived characters without splitting emoji sequences."""
    if not text:
        return []
    clusters: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        cluster = ch
        i += 1
        cp = ord(ch)
        # Regional-indicator flag: pair two consecutive RI symbols.
        if 0x1F1E6 <= cp <= 0x1F1FF and i < n and 0x1F1E6 <= ord(text[i]) <= 0x1F1FF:
            cluster += text[i]
            i += 1
        while i < n:
            nxt = text[i]
            if ord(nxt) == 0x200D:  # ZWJ joins the next base character
                cluster += nxt
                i += 1
                if i < n:
                    cluster += text[i]
                    i += 1
                continue
            if _is_extend(nxt):
                cluster += nxt
                i += 1
                continue
            break
        clusters.append(cluster)
    return clusters


def text_atoms(text: str) -> list[str]:
    """Split text into grapheme clusters, keeping ``[emoji]`` shortcodes whole.

    Used by wrapping / truncation so a shortcode like ``[笑哭R]`` is treated as
    one unbreakable atom instead of six separate glyphs.
    """
    value = str(text or "")
    if not value:
        return []
    atoms: list[str] = []
    for part in _EMOJI_TOKEN_SPLIT_RE.split(value):
        if not part:
            continue
        if part.startswith("[") and part.endswith("]"):
            atoms.append(part)
        else:
            atoms.extend(grapheme_clusters(part))
    return atoms


def truncate_clusters(text: str, limit: int, ellipsis: str = "…") -> str:
    """Truncate to at most ``limit`` grapheme clusters, preserving emoji sequences."""
    if limit <= 0:
        return ""
    clusters = text_atoms(str(text or ""))
    if len(clusters) <= limit:
        return str(text or "")
    keep = max(0, limit - (1 if ellipsis else 0))
    return "".join(clusters[:keep]).rstrip() + ellipsis


def fit_clusters(text: str, measure: Any, max_width: float, ellipsis: str = "…") -> str:
    """Trim grapheme clusters from the end until ``text + ellipsis`` fits."""
    if measure(text) <= max_width:
        return text
    clusters = text_atoms(text)
    while clusters and measure("".join(clusters) + ellipsis) > max_width:
        clusters.pop()
    return ("".join(clusters) + ellipsis) if clusters else ellipsis


def _apply_bold_variation(font: Any) -> None:
    """Select the bold named instance on variable fonts when available."""
    try:
        names = font.get_variation_names()
    except Exception:
        return
    if not names:
        return
    decoded: list[str] = []
    for name in names:
        try:
            decoded.append(name.decode("utf-8") if isinstance(name, bytes) else str(name))
        except Exception:
            decoded.append(str(name))
    for preferred in ("Bold", "SemiBold", "Semi Bold", "Demi Bold"):
        if preferred in decoded:
            try:
                font.set_variation_by_name(preferred)
                return
            except Exception:
                pass


def _apply_weight_variation(font: Any, weight: int | None) -> None:
    """Select an intermediate weight on variable fonts (e.g. 540 ≈ Medium).

    Static fonts silently ignore the request; cards simply keep their regular
    cut in that case.
    """
    if not weight:
        return
    target = max(1, min(1000, int(weight)))
    try:
        axes = font.get_variation_axes()
    except Exception:
        axes = None
    if axes:
        values: list[float] = []
        found = False
        for axis in axes:
            name = axis.get("name") if isinstance(axis, dict) else None
            try:
                label = (
                    name.decode("utf-8", "ignore")
                    if isinstance(name, bytes)
                    else str(name or "")
                )
            except Exception:
                label = ""
            default = axis.get("default", 400) if isinstance(axis, dict) else 400
            if "weight" in label.lower() or label.strip().lower() == "wght":
                values.append(target)
                found = True
            else:
                values.append(default)
        if found:
            try:
                font.set_variation_by_axes(values)
                return
            except Exception:
                pass
    try:
        names = font.get_variation_names()
    except Exception:
        return
    decoded = {
        (name.decode("utf-8", "ignore") if isinstance(name, bytes) else str(name)): name
        for name in (names or [])
    }
    preferences = (
        ("SemiBold", "Semi Bold", "Medium", "Bold")
        if target >= 600
        else ("Medium", "SemiBold", "Regular")
    )
    for preferred in preferences:
        if preferred in decoded:
            try:
                font.set_variation_by_name(preferred)
                return
            except Exception:
                pass


_COLOR_EMOJI_FONT_HINTS = (
    "seguiemj",
    "notocoloremoji",
    "applecoloremoji",
    "samsungcoloremoji",
    "twemojicoloremoji",
    "openmoji-color",
    "color emoji",
    "color_emoji",
)


def _is_color_emoji_font_path(path: Any) -> bool:
    try:
        name = Path(str(path)).name.lower()
    except Exception:
        name = str(path).lower()
    return any(hint in name for hint in _COLOR_EMOJI_FONT_HINTS)


def _is_emoji_cluster(cluster: str) -> bool:
    """Whether the cluster should prefer a colour emoji face over symbols."""
    if not cluster:
        return False
    if "\u20e3" in cluster:  # combining enclosing keycap
        return True
    has_vs16 = "\ufe0f" in cluster
    for ch in cluster:
        cp = ord(ch)
        if 0x1F000 <= cp <= 0x1FAFF:
            return True
        if has_vs16 and (0x2190 <= cp <= 0x2BFF or 0x3030 <= cp <= 0x3299):
            return True
    return False


def _is_latin_text(cluster: str) -> bool:
    for ch in cluster:
        if _is_default_ignorable(ch):
            continue
        cp = ord(ch)
        if cp >= 0x2E80 or 0x3000 <= cp <= 0x303F:
            return False
    return True


class TextFont:
    """Pillow font wrapper with per-codepoint fallback and grapheme-safe width.

    A card can use a CJK face and a separate Latin face.  ASCII / Latin
    characters prefer the Latin face, CJK and other scripts prefer the CJK
    face, and both share the symbol / emoji fallback chain.
    """

    def __init__(
        self,
        primary_path: Any,
        fallback_paths: list[Any] | tuple[Any, ...],
        size: int,
        latin_path: Any = None,
        bold: bool = False,
        weight: int | None = None,
    ) -> None:
        self.size = int(size)
        self.bold = bool(bold)
        self.weight = int(weight) if weight else None
        self._primary = ImageFont.truetype(str(primary_path), self.size)
        if bold:
            _apply_bold_variation(self._primary)
        elif self.weight:
            _apply_weight_variation(self._primary, self.weight)
        self._fonts: list[Any] = [self._primary]
        self._font_paths: list[str] = [str(primary_path)]
        self._latin_index: int | None = None
        if latin_path:
            latin_key = canonical_font_path(latin_path)
            primary_key = canonical_font_path(primary_path)
            if latin_key != primary_key:
                try:
                    latin_font = ImageFont.truetype(str(latin_path), self.size)
                    if bold:
                        _apply_bold_variation(latin_font)
                    elif self.weight:
                        _apply_weight_variation(latin_font, self.weight)
                    # Replace the primary reference in case primary was a
                    # relative path and resolve() string differs.
                    self._font_paths[0] = primary_key
                    self._latin_index = len(self._fonts)
                    self._fonts.append(latin_font)
                    self._font_paths.append(latin_key)
                except Exception:
                    self._latin_index = None
        for path in fallback_paths:
            key = canonical_font_path(path)
            if key in self._font_paths:
                continue
            try:
                fallback_font = ImageFont.truetype(str(path), self.size)
                if self.weight and not _is_color_emoji_font_path(path):
                    _apply_weight_variation(fallback_font, self.weight)
                self._fonts.append(fallback_font)
                self._font_paths.append(key)
            except Exception:
                continue
        self._cmaps = [cmap_ranges_for_path(path) for path in self._font_paths]
        self._color_fonts: set[int] = {
            index
            for index, path in enumerate(self._font_paths)
            if _is_color_emoji_font_path(path)
        }
        self._promote_cjk_primary()
        # Only fonts without a readable cmap need glyph-mask probing; compute
        # those signatures lazily so cold renderers do not rasterise every
        # fallback font for an unused probe glyph.
        self._missing_sigs: dict[int, tuple[Any, ...] | None] = {}
        self._cover_cache: dict[tuple[int, str], bool] = {}
        self._text_cache: dict[str, list[tuple[int, str]]] = {}
        self._width_cache: dict[str, float] = {}
        # Per-run widths (``(font_index, text)`` -> px) so mixed-font / emoji
        # lines do not re-shape every run on each measurement or draw call.
        self._part_width_cache: dict[tuple[int, str], float] = {}
        self._emoji_gen = emoji_assets.generation() - 1

    def _promote_cjk_primary(self) -> None:
        """Never let a Latin-only face sit in the CJK primary slot.

        A custom decorative font (Poppins, Inter, ...) may be chosen as the
        card font.  If it has no CJK glyphs, swap a CJK-capable fallback into
        slot 0 and keep the custom face as the Latin face instead.  This avoids
        Chinese text turning into ``.notdef`` tofu boxes even when the caller
        bypasses font resolution.
        """
        if len(self._fonts) < 2 or self._cmaps[0] is None:
            return
        if font_covers_cjk(self._font_paths[0]) is not False:
            return
        replacement: int | None = None
        for index in range(1, len(self._fonts)):
            if font_covers_cjk(self._font_paths[index]) is not False:
                replacement = index
                break
        if replacement is None:
            return
        old_latin = self._latin_index
        self._fonts[0], self._fonts[replacement] = self._fonts[replacement], self._fonts[0]
        self._font_paths[0], self._font_paths[replacement] = (
            self._font_paths[replacement],
            self._font_paths[0],
        )
        self._cmaps[0], self._cmaps[replacement] = self._cmaps[replacement], self._cmaps[0]
        self._color_fonts = {
            index
            for index, path in enumerate(self._font_paths)
            if _is_color_emoji_font_path(path)
        }
        self._primary = self._fonts[0]
        if old_latin is None:
            self._latin_index = replacement
        elif old_latin == replacement:
            self._latin_index = replacement

    @property
    def primary(self) -> Any:
        """The underlying Pillow font for the main CJK face."""
        return self._primary

    def _mask_signature(self, font: Any, ch: str) -> tuple[Any, ...]:
        try:
            mask = font.getmask(ch, mode="L")
            return (mask.size, bytes(mask))
        except Exception:
            return ()

    def _missing_signature(self, index: int) -> tuple[Any, ...] | None:
        try:
            font = self._fonts[index]
            return self._mask_signature(font, _MISSING_PROBE)
        except Exception:
            return None

    def _covers(self, index: int, ch: str) -> bool:
        if not ch or ch.isspace() or _is_default_ignorable(ch):
            return True
        key = (index, ch)
        cached = self._cover_cache.get(key)
        if cached is not None:
            return cached
        cmap_result = cmap_covers(self._cmaps[index], ord(ch))
        if cmap_result is not None:
            self._cover_cache[key] = bool(cmap_result)
            return bool(cmap_result)
        if index not in self._missing_sigs:
            self._missing_sigs[index] = self._missing_signature(index)
        missing = self._missing_sigs[index]
        if index == 0 and missing is not None and ord(ch) < 0x80:
            # ASCII is present in every CJK font and avoids probing per glyph.
            self._cover_cache[key] = True
            return True
        font = self._fonts[index]
        sig = self._mask_signature(font, ch)
        covered = bool(sig) and sig != missing
        self._cover_cache[key] = covered
        return covered

    def _candidate_order(self, cluster: str) -> list[int]:
        order: list[int] = []
        if _is_latin_text(cluster) and self._latin_index is not None:
            order.append(self._latin_index)
        if 0 not in order:
            order.append(0)
        if self._latin_index is not None and self._latin_index not in order:
            order.append(self._latin_index)
        for index in range(len(self._fonts)):
            if index not in order:
                order.append(index)
        if self._color_fonts and _is_emoji_cluster(cluster):
            color_order = [
                index for index in range(len(self._fonts)) if index in self._color_fonts
            ]
            order = color_order + [index for index in order if index not in self._color_fonts]
        return order

    def _first_covering_index(self, ch: str) -> int | None:
        """Return the first face that can draw ``ch``, or ``None`` if unsupported."""
        for candidate in self._candidate_order(ch):
            if self._covers(candidate, ch):
                return candidate
        return None

    def _resolve_cluster(self, cluster: str) -> int | None:
        needed = [ch for ch in cluster if not _is_default_ignorable(ch)]
        if not needed:
            return 0
        for index in self._candidate_order(cluster):
            if all(self._covers(index, ch) for ch in needed):
                return index
        return None

    def _fallback_pieces(
        self, ch: str, depth: int = 0
    ) -> list[tuple[int, str]]:
        """Map an unsupported character to drawable text instead of ``.notdef`` tofu.

        Tries a curated decorative substitution, then Unicode compatibility
        decomposition (e.g. mathematical/styled letters -> plain letters), and
        finally replaces unsupported letters/digits with ``?`` while dropping
        invisible combining marks and purely decorative symbols.
        """
        if not ch or depth > 3 or ch.isspace() or _is_default_ignorable(ch):
            return []
        mapped = _FALLBACK_SUBSTITUTIONS.get(ch)
        if mapped and mapped != ch:
            pieces: list[tuple[int, str]] = []
            for sub in mapped:
                index = self._first_covering_index(sub)
                if index is not None:
                    pieces.append((index, sub))
                else:
                    pieces.extend(self._fallback_pieces(sub, depth + 1))
            if pieces:
                return pieces
        normalized = unicodedata.normalize("NFKC", ch)
        if normalized and normalized != ch:
            pieces = []
            for sub in normalized:
                index = self._first_covering_index(sub)
                if index is not None:
                    pieces.append((index, sub))
                else:
                    pieces.extend(self._fallback_pieces(sub, depth + 1))
            if pieces:
                return pieces
        category = unicodedata.category(ch)
        if category and category[0] in ("L", "N"):
            question = self._first_covering_index("?")
            if question is not None:
                return [(question, "?")]
        return []

    @staticmethod
    def _clean_fallback_piece(cluster: str) -> str:
        """Drop emoji joiners / modifiers Pillow cannot shape in fallback runs."""
        out: list[str] = []
        for ch in cluster:
            cp = ord(ch)
            if _is_default_ignorable(ch):
                continue
            if 0x1F3FB <= cp <= 0x1F3FF or 0x1F9B0 <= cp <= 0x1F9B3:
                continue
            out.append(ch)
        return "".join(out)

    def _segments(self, text: str) -> list[tuple[int, str]]:
        gen = emoji_assets.generation()
        if self._emoji_gen != gen:
            # A prefetched official emoji bitmap became available: segmentation
            # and widths cached before that are stale.
            self._emoji_gen = gen
            self._text_cache.clear()
            self._width_cache.clear()
            self._part_width_cache.clear()
        cached = self._text_cache.get(text)
        if cached is not None:
            return cached
        segments: list[tuple[int, str]] = []
        for chunk in _EMOJI_TOKEN_SPLIT_RE.split(text):
            if not chunk:
                continue
            if chunk.startswith("[") and chunk.endswith("]"):
                # Real platform emoji artwork if we have it, else the Unicode
                # fallback kept by emoji_compat; never leave ``[笑哭R]`` raw.
                if emoji_assets.get_emoji_image(chunk) is not None:
                    segments.append((_EMOJI_IMAGE_INDEX, chunk))
                    continue
                inner = chunk[1:-1]
                mapped = lookup_emoji(inner)
                if mapped:
                    chunk = mapped
                elif ":" in inner:
                    # Namespaced platform token whose bitmap was not available:
                    # show the original shortcode name instead of ``[bili:x]``.
                    prefix, _, bare = inner.partition(":")
                    if prefix in PLATFORM_EMOJI_PREFIX.values() and bare.strip():
                        chunk = f"[{bare.strip()}]"
            for cluster in grapheme_clusters(chunk):
                apple_token = apple_emoji_token(cluster)
                if apple_token and emoji_assets.get_emoji_image(apple_token) is not None:
                    # Standard Unicode emoji drawn with Apple-style artwork
                    # instead of the operating system's emoji font.
                    segments.append((_EMOJI_IMAGE_INDEX, apple_token))
                    continue
                chosen = self._resolve_cluster(cluster)
                if chosen is not None:
                    piece_text = cluster if chosen == 0 else self._clean_fallback_piece(cluster)
                    pieces = [(chosen, piece_text)] if piece_text else []
                else:
                    # No single face covers the whole cluster: resolve per code point,
                    # keeping combining marks with their preceding base character.
                    pieces = []
                    for ch in cluster:
                        if _is_default_ignorable(ch) or 0x1F3FB <= ord(ch) <= 0x1F3FF:
                            continue
                        idx = self._first_covering_index(ch)
                        if idx is None:
                            pieces.extend(self._fallback_pieces(ch))
                        else:
                            pieces.append((idx, ch))
                for idx, piece in pieces:
                    if segments and segments[-1][0] == idx:
                        segments[-1] = (idx, segments[-1][1] + piece)
                    else:
                        segments.append((idx, piece))
        if len(self._text_cache) > 512:
            self._text_cache.clear()
        self._text_cache[text] = segments
        return segments

    def _emoji_side(self, token: str = "") -> int:
        """Pixel box size for an inline emoji bitmap (roughly 1em tall)."""
        scale = 1.05 if str(token).startswith("apple:") else 1.12
        return max(12, int(round(self.size * scale)))

    def _emoji_advance(self, token: str = "") -> float:
        side = self._emoji_side(token)
        gap = max(1.0, round(self.size * 0.04))
        return float(side) + gap

    def _part_width(self, index: int, part: str) -> float:
        key = (index, part)
        cached = self._part_width_cache.get(key)
        if cached is not None:
            return cached
        width = self._fonts[index].getlength(part)
        if len(self._part_width_cache) > 2048:
            self._part_width_cache.clear()
        self._part_width_cache[key] = width
        return width

    def _segments_width(self, segments: list[tuple[int, str]]) -> float:
        total = 0.0
        for index, part in segments:
            if index == _EMOJI_IMAGE_INDEX:
                total += self._emoji_advance(part)
            else:
                total += self._part_width(index, part)
        return total

    def getlength(self, text: str) -> float:
        if not text:
            return 0.0
        cached = self._width_cache.get(text)
        if cached is not None:
            return cached
        segments = self._segments(text)
        if len(segments) == 1 and segments[0][0] != _EMOJI_IMAGE_INDEX:
            width = self._part_width(segments[0][0], segments[0][1])
        else:
            width = self._segments_width(segments)
        if len(self._width_cache) > 2048:
            self._width_cache.clear()
        self._width_cache[text] = width
        return width

    def getbbox(self, text: str, *args: Any, **kwargs: Any) -> tuple[float, float, float, float]:
        """Pillow-compatible line box for callers that vertically center text."""
        if not text:
            return (0.0, 0.0, 0.0, 0.0)
        try:
            ascent, descent = self._primary.getmetrics()
            height = float(ascent + descent)
        except Exception:
            height = float(self.size)
        return (0.0, 0.0, float(self.getlength(text)), height)

    def draw(
        self,
        draw: Any,
        xy: tuple[float, float],
        text: str,
        fill: Any,
        anchor: str | None = None,
    ) -> None:
        if not text:
            return
        segments = self._segments(text)
        if len(segments) == 1 and segments[0][0] != _EMOJI_IMAGE_INDEX:
            idx, part = segments[0]
            self._draw_piece(draw, xy, part, idx, fill, anchor)
            return
        x, y = xy
        total = self._width_cache.get(text)
        if total is None:
            total = self._segments_width(segments)
        anchor = anchor or "la"
        horizontal = anchor[0] if anchor else "l"
        vertical = anchor[1] if len(anchor) > 1 else "a"
        if horizontal == "m":
            x -= total / 2
        elif horizontal == "r":
            x -= total
        ascent, descent = self._primary.getmetrics()
        if vertical == "s":
            baseline = y
        elif vertical == "m":
            baseline = y + (ascent - descent) / 2
        elif vertical in ("d", "b"):
            baseline = y - descent
        else:  # ascender/top, matching Pillow's default "la"
            baseline = y + ascent
        cursor = x
        for index, part in segments:
            if index == _EMOJI_IMAGE_INDEX:
                self._draw_emoji(draw, cursor, baseline, part)
                cursor += self._emoji_advance(part)
                continue
            self._draw_piece(draw, (cursor, baseline), part, index, fill, "ls")
            cursor += self._part_width(index, part)

    def _draw_emoji(self, draw: Any, x: float, baseline: float, token: str) -> None:
        """Paste an official emoji bitmap inline, vertically centered on the em box."""
        side = self._emoji_side(token)
        image = emoji_assets.get_emoji_image(token, side)
        if image is None:
            return
        target = getattr(draw, "_image", None)
        if target is None:
            target = getattr(draw, "im", None)
        if target is None:
            return
        left = int(round(x)) + 1
        # Center the bitmap on the CJK glyph box (baseline - ~0.37em).
        center_y = baseline - self.size * 0.37
        top = int(round(center_y - side / 2.0))
        try:
            target.paste(image, (left, top), image)
        except Exception:
            pass

    def _draw_piece(
        self,
        draw: Any,
        xy: tuple[float, float],
        text: str,
        index: int,
        fill: Any,
        anchor: str | None = None,
    ) -> None:
        font = self._fonts[index]
        kwargs: dict[str, Any] = {"font": font, "fill": fill}
        if anchor:
            kwargs["anchor"] = anchor
        if index in self._color_fonts:
            try:
                draw.text(xy, text, embedded_color=True, **kwargs)
                return
            except Exception:
                # Font without usable colour layers (or unsupported Pillow
                # build): drop back to monochrome glyph drawing permanently.
                self._color_fonts.discard(index)
        draw.text(xy, text, **kwargs)


def draw_text(
    draw: Any,
    xy: tuple[float, float],
    text: str,
    font: Any,
    fill: Any,
    anchor: str | None = None,
) -> None:
    """Draw text with a ``TextFont`` wrapper (or plain Pillow font)."""
    if isinstance(font, TextFont):
        font.draw(draw, xy, text, fill, anchor)
        return
    kwargs: dict[str, Any] = {"font": font, "fill": fill}
    if anchor:
        kwargs["anchor"] = anchor
    draw.text(xy, text, **kwargs)


__all__ = [
    "TextFont",
    "cmap_covers",
    "cmap_ranges_for_path",
    "draw_text",
    "fit_clusters",
    "font_covers_cjk",
    "grapheme_clusters",
    "text_atoms",
    "truncate_clusters",
]