"""Gear options mode: Raid / Group / F2P BiS catalog selection."""

from __future__ import annotations

import json

from inventory_parser import character_column_order as settings_store

GEAR_MODE_RAID = "raid"
GEAR_MODE_GROUP = "group"
GEAR_MODE_F2P = "f2p"

GEAR_MODES: tuple[str, ...] = (GEAR_MODE_RAID, GEAR_MODE_GROUP, GEAR_MODE_F2P)
DEFAULT_GEAR_MODE = GEAR_MODE_RAID

_GEAR_MODE_LABELS: dict[str, str] = {
    GEAR_MODE_RAID: "Raid",
    GEAR_MODE_GROUP: "Group",
    GEAR_MODE_F2P: "F2P",
}

_BIS_SECTION_TITLES: dict[str, str] = {
    GEAR_MODE_RAID: "Raid BiS",
    GEAR_MODE_GROUP: "Group BiS",
    GEAR_MODE_F2P: "F2P BiS",
}


def normalize_gear_mode(value: object) -> str:
    text = str(value or "").strip().casefold()
    if text in GEAR_MODES:
        return text
    return DEFAULT_GEAR_MODE


def default_gear_mode() -> str:
    return DEFAULT_GEAR_MODE


def gear_mode_label(mode: object) -> str:
    return _GEAR_MODE_LABELS.get(normalize_gear_mode(mode), _GEAR_MODE_LABELS[DEFAULT_GEAR_MODE])


def bis_section_title(mode: object) -> str:
    return _BIS_SECTION_TITLES.get(
        normalize_gear_mode(mode), _BIS_SECTION_TITLES[DEFAULT_GEAR_MODE]
    )


def uses_group_catalog(mode: object) -> bool:
    return normalize_gear_mode(mode) in (GEAR_MODE_GROUP, GEAR_MODE_F2P)


def filters_non_prestige(mode: object) -> bool:
    return normalize_gear_mode(mode) == GEAR_MODE_F2P


def uses_rank1_spells_only(mode: object) -> bool:
    """True when Free-to-Play accounts may only scribe Rank 1 spells."""
    return normalize_gear_mode(mode) == GEAR_MODE_F2P


def without_prestige(items: list, *, mode: object) -> list:
    """Drop Prestige-tagged entries when mode is F2P; otherwise return ``items``."""
    if not filters_non_prestige(mode):
        return items
    out = []
    for item in items:
        if bool(getattr(item, "prestige", False)):
            continue
        out.append(item)
    return out


def gear_mode_choices() -> list[dict[str, str]]:
    return [
        {"id": mode, "label": _GEAR_MODE_LABELS[mode]}
        for mode in GEAR_MODES
    ]


def save_gear_mode(value: object) -> str:
    path = settings_store.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = settings_store.load_settings()
    normalized = normalize_gear_mode(value)
    settings["gear_mode"] = normalized
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return normalized


def saved_gear_mode() -> str:
    return normalize_gear_mode(settings_store.load_settings().get("gear_mode"))
