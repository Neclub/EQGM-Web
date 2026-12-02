"""Appearance theme ids shared by the desktop window and HTML reports."""

from __future__ import annotations

import json

from inventory_parser import character_column_order as settings_store

THEME_IDS = (
    "current",
    "classic",
    "velious",
    "luclin",
    "planes",
    "leather",
    "stone",
    "emerald",
    "crimson",
    "brass",
)
DEFAULT_THEME = "current"
_THEME_ID_SET = frozenset(THEME_IDS)
# Parchment was the bright paper look; keep that saved choice on the dark replacement.
_THEME_ALIASES = {"parchment": "leather"}

THEME_LABELS: dict[str, str] = {
    "current": "Default",
    "classic": "Classic EQ",
    "velious": "Velious",
    "luclin": "Luclin",
    "planes": "Planes",
    "leather": "Leather",
    "stone": "Stone",
    "emerald": "Emerald",
    "crimson": "Crimson",
    "brass": "Brass",
}

# Page background for the pywebview frame. Keep in sync with --bg in the GUI CSS.
THEME_BACKGROUNDS: dict[str, str] = {
    "current": "#07080f",
    "classic": "#0a0908",
    "velious": "#071018",
    "luclin": "#0c0814",
    "planes": "#100c0a",
    "leather": "#16120e",
    "stone": "#121416",
    "emerald": "#07110c",
    "crimson": "#10080a",
    "brass": "#0c1218",
}


def normalize_theme(value: object) -> str:
    if isinstance(value, str):
        value = _THEME_ALIASES.get(value, value)
        if value in _THEME_ID_SET:
            return value
    return DEFAULT_THEME


def theme_choices() -> list[dict[str, str]]:
    return [{"id": theme_id, "label": THEME_LABELS[theme_id]} for theme_id in THEME_IDS]


def theme_background(theme_id: str) -> str:
    return THEME_BACKGROUNDS[normalize_theme(theme_id)]


def _save_theme(key: str, value: object) -> str:
    theme = normalize_theme(value)
    path = settings_store.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = settings_store.load_settings()
    settings[key] = theme
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return theme


def save_gui_theme(value: object) -> str:
    return _save_theme("gui_theme", value)


def saved_gui_theme() -> str:
    return normalize_theme(settings_store.load_settings().get("gui_theme"))
