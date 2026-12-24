"""Schema-driven configuration helpers shared by AstrBot and standalone modes.

The WebUI settings page is generated from ``_conf_schema.json`` so every option
exposed by the plugin schema can be viewed and edited in the WebUI and stays in
sync with the original AstrBot plugin configuration (``AstrBotConfig``) or the
standalone ``data/config.json`` file.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any, Mapping

from .card_style_prefs import normalize_platform_style_map, platform_style_map_to_text
from .config import (
    DEFAULT_BASE_URL,
    PluginSettings,
    _as_bool,
    _as_int,
    _as_list,
    _section,
    normalize_base_url,
)

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "_conf_schema.json"
SECTION_LABELS = {
    "api": "解析引擎与解析服务",
    "rules": "触发规则",
    "subscribe": "订阅推送",
    "send": "发送设置",
}
# Legacy flat keys accepted by the old WebUI / local server payloads.
LEGACY_FLAT_KEYS = {"api_timeout": ("api", "timeout")}
_SECRET_TOKENS = ("api_key", "cookie", "secret", "token", "password")
_schema_cache: dict[str, Any] = {"mtime": None, "schema": {}}


def load_schema(schema_path: Path | None = None) -> dict[str, Any]:
    """Load ``_conf_schema.json`` (cached by mtime)."""
    path = schema_path or SCHEMA_PATH
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _schema_cache["mtime"] == mtime and _schema_cache["schema"]:
        return _schema_cache["schema"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    _schema_cache["mtime"] = mtime
    _schema_cache["schema"] = data
    return data


def schema_groups(schema_path: Path | None = None) -> list[dict[str, Any]]:
    """Return the configuration schema as ordered groups for the WebUI."""
    schema = load_schema(schema_path)
    groups: list[dict[str, Any]] = []
    for sec, sec_obj in schema.items():
        if not isinstance(sec_obj, dict) or not isinstance(sec_obj.get("items"), dict):
            continue
        fields: list[dict[str, Any]] = []
        for key, field in sec_obj["items"].items():
            if not isinstance(field, dict):
                continue
            ftype = str(field.get("type") or "string").lower()
            lower_key = str(key).lower()
            fields.append(
                {
                    "key": key,
                    "type": ftype,
                    "description": str(field.get("description") or key),
                    "hint": str(field.get("hint") or ""),
                    "default": field.get("default"),
                    "options": list(field.get("options") or []),
                    "slider": field.get("slider") if isinstance(field.get("slider"), dict) else None,
                    "secret": ftype == "string" and any(tok in lower_key for tok in _SECRET_TOKENS),
                    "multiline": ftype == "text",
                }
            )
        groups.append(
            {
                "key": sec,
                "title": str(sec_obj.get("description") or SECTION_LABELS.get(sec, sec)),
                "collapsed": bool(sec_obj.get("collapsed", False)),
                "fields": fields,
            }
        )
    return groups


def _cookies_to_text(value: Any) -> str:
    if isinstance(value, Mapping):
        lines = []
        for key, raw in value.items():
            name = str(key or "").strip()
            cookie = str(raw or "").strip()
            if name and cookie:
                lines.append(f"{name}={cookie}")
        return "\n".join(lines)
    return str(value or "").strip()


def _display_value(key: str, field: Mapping[str, Any], value: Any) -> Any:
    ftype = str(field.get("type") or "string").lower()
    default = field.get("default")
    if ftype == "bool":
        return _as_bool(value, bool(default))
    if ftype == "int":
        slider = field.get("slider") or {}
        fallback = default if isinstance(default, int) else 0
        return _as_int(value, fallback, slider.get("min"), slider.get("max"))
    if ftype == "list":
        return _as_list(value)
    if key == "platform_cookies":
        return _cookies_to_text(value)
    if key == "card_platform_styles":
        return platform_style_map_to_text(value)
    if value is None:
        return str(default or "")
    return str(value)


def effective_values(raw_config: Any, schema_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Current effective configuration values grouped by schema section."""
    schema = load_schema(schema_path)
    values: dict[str, dict[str, Any]] = {}
    for sec, sec_obj in schema.items():
        if not isinstance(sec_obj, dict) or not isinstance(sec_obj.get("items"), dict):
            continue
        raw_sec = _section(raw_config, sec)
        sec_values: dict[str, Any] = {}
        for key, field in sec_obj["items"].items():
            if not isinstance(field, dict):
                continue
            value = raw_sec[key] if key in raw_sec else field.get("default")
            if key == "card_style":
                try:
                    from .card_styles import normalize_style

                    value = normalize_style(value)
                except Exception:
                    if value == "液态玻璃":
                        value = "毛玻璃"
            sec_values[key] = _display_value(key, field, value)
        values[sec] = sec_values
    return values


def config_fingerprint(raw_config: Any) -> str:
    try:
        return json.dumps(raw_config, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        return ""


def _split_list_text(text: str) -> list[str]:
    return _as_list(text.replace("\r", "\n").replace("\n", ","))


def _coerce_field(key: str, field: Mapping[str, Any], value: Any) -> tuple[Any, str]:
    ftype = str(field.get("type") or "string").lower()
    desc = str(field.get("description") or key)
    default = field.get("default")

    if ftype == "bool":
        return _as_bool(value, bool(default)), ""

    if ftype == "int":
        if isinstance(value, bool):
            return None, f"「{desc}」必须是整数"
        try:
            number = int(value.strip()) if isinstance(value, str) else int(value)
        except (TypeError, ValueError):
            return None, f"「{desc}」必须是整数"
        slider = field.get("slider") or {}
        low, high = slider.get("min"), slider.get("max")
        if isinstance(low, (int, float)):
            number = max(int(low), number)
        if isinstance(high, (int, float)):
            number = min(int(high), number)
        return number, ""

    if ftype == "list":
        if isinstance(value, str):
            items = _split_list_text(value)
        else:
            items = _as_list(value)
        options = list(field.get("options") or [])
        if options:
            items = [item for item in items if item in options]
        return items, ""

    # string / text
    if key == "platform_cookies":
        return _cookies_to_text(value), ""
    if key == "card_platform_styles":
        return platform_style_map_to_text(normalize_platform_style_map(value)), ""

    text_value = "" if value is None else str(value)
    if ftype == "string":
        text_value = text_value.strip()
        if key == "card_style" and text_value == "液态玻璃":
            text_value = "毛玻璃"
        options = list(field.get("options") or [])
        if options and text_value not in options:
            return None, f"「{desc}」取值无效：{text_value or '（空）'}"
        if key == "base_url":
            if not text_value:
                return None, "「解析服务地址」不能为空"
            text_value = normalize_base_url(text_value)
    return text_value, ""


def _iter_patches(
    payload: Any, schema: Mapping[str, Any]
) -> tuple[dict[str, dict[str, Any]], dict[str, tuple[str, Mapping[str, Any]]]]:
    patches: dict[str, dict[str, Any]] = {}
    field_index: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for sec, sec_obj in schema.items():
        if not isinstance(sec_obj, dict) or not isinstance(sec_obj.get("items"), dict):
            continue
        for key, field in sec_obj["items"].items():
            if isinstance(field, dict):
                field_index[key] = (sec, field)
    if not isinstance(payload, Mapping):
        return patches, field_index

    source: Mapping[str, Any] = payload
    for wrapper in ("values", "config"):
        inner = payload.get(wrapper)
        if isinstance(inner, Mapping) and len(payload) <= 2 and wrapper in payload:
            source = inner
            break

    for key, value in source.items():
        sec_obj = schema.get(key)
        if (
            isinstance(value, Mapping)
            and isinstance(sec_obj, Mapping)
            and isinstance(sec_obj.get("items"), dict)
        ):
            patches.setdefault(key, {}).update(value)
            continue
        if key in field_index:
            sec, _field = field_index[key]
            patches.setdefault(sec, {})[key] = value
            continue
        if key in LEGACY_FLAT_KEYS:
            sec, target = LEGACY_FLAT_KEYS[key]
            patches.setdefault(sec, {})[target] = value
    return patches, field_index


def sync_settings_from_raw(settings: PluginSettings, raw_config: Any) -> None:
    """Copy freshly parsed values from ``raw_config`` onto ``settings`` in place.

    Every component holds a reference to the same ``PluginSettings`` object, so
    updating attributes in place propagates to the whole plugin immediately.
    """
    fresh = PluginSettings.from_config(raw_config)
    for item in dataclasses.fields(PluginSettings):
        if item.name == "_raw_config":
            continue
        setattr(settings, item.name, getattr(fresh, item.name))
    try:
        settings._raw_config = raw_config
    except Exception:
        pass


def apply_config_update(
    settings: PluginSettings, raw_config: Any, payload: Any
) -> dict[str, Any]:
    """Validate ``payload``, write it into ``raw_config`` and refresh ``settings``.

    Returns ``{"ok": bool, "message": str, "changed": [section.key, ...], "saved": bool}``.
    """
    schema = load_schema()
    if not schema:
        return {"ok": False, "message": "未找到配置模板 _conf_schema.json", "changed": [], "saved": False}
    patches, field_index = _iter_patches(payload, schema)
    if not patches:
        return {"ok": False, "message": "没有可更新的配置项", "changed": [], "saved": False}

    errors: list[str] = []
    coerced: dict[str, dict[str, Any]] = {}
    for sec, kv in patches.items():
        for key, value in kv.items():
            info = field_index.get(key)
            if not info or info[0] != sec:
                continue
            new_value, error = _coerce_field(key, info[1], value)
            if error:
                errors.append(error)
                continue
            coerced.setdefault(sec, {})[key] = new_value
    if errors:
        return {"ok": False, "message": "；".join(errors), "changed": [], "saved": False}
    if not coerced:
        return {"ok": False, "message": "没有可更新的配置项", "changed": [], "saved": False}

    old_values = effective_values(raw_config)
    changed: list[str] = []
    for sec, kv in coerced.items():
        section = raw_config.get(sec) if hasattr(raw_config, "get") else None
        if not isinstance(section, dict):
            section = {}
            try:
                raw_config[sec] = section
            except Exception:
                pass
        for key, value in kv.items():
            if old_values.get(sec, {}).get(key) != value:
                changed.append(f"{sec}.{key}")
            section[key] = value

    sync_settings_from_raw(settings, raw_config)

    saved = False
    save = getattr(raw_config, "save_config", None)
    if callable(save):
        try:
            save()
            saved = True
        except Exception as exc:
            return {
                "ok": False,
                "message": f"写入配置文件失败：{exc}",
                "changed": changed,
                "saved": False,
            }

    if changed:
        message = f"配置已保存并生效（更新 {len(changed)} 项）"
    else:
        message = "配置已同步"
    return {"ok": True, "message": message, "changed": changed, "saved": saved}


def needs_client_reconfigure(changed: list[str]) -> bool:
    for key in changed:
        if key.startswith("api.") or key in (
            "rules.remove_watermark",
            "rules.disabled_platforms",
            "send.card_style",
            "send.card_platform_styles",
            "send.card_theme",
            "send.card_font_zh",
            "send.card_font_en",
            "send.custom_font_path",
        ):
            return True
    return False


__all__ = [
    "DEFAULT_BASE_URL",
    "apply_config_update",
    "config_fingerprint",
    "effective_values",
    "load_schema",
    "needs_client_reconfigure",
    "schema_groups",
    "sync_settings_from_raw",
]