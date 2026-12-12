"""Target expansion selection for gearing reports (GUI dropdown + export caps)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from inventory_parser.achievement_parser import (
    EXPANSIONS_NEWEST_FIRST,
    format_expansion_label,
)
from inventory_parser import character_column_order as settings_store
from inventory_parser.eqresource_expansions import build_raid_bis_by_expansion

FOF_NAME = "Favors of Fortune"
FOF_YEAR = 2026

# Raid BiS EQ Resource hosts / vendor pages (all live raidarmor hosts, FoF first).
RAID_BIS_BY_EXPANSION: dict[str, dict[str, str]] = build_raid_bis_by_expansion()

# Still have Raid BiS hosts, but omitted from the Gear-up-to select.
DROPDOWN_EXCLUDED_EXPANSIONS: frozenset[str] = frozenset(
    {
        "Veil of Alaris",
        "House of Thule",
        "The Serpent's Spine",
    }
)

# Top raid tier treated as "current green" for Team Gear coloring
# (only expansions that have codes in gear_tiers.py).
CURRENT_RAID_TIER_BY_EXPANSION: dict[str, str] = {
    "Favors of Fortune": "FOF-R2",
    "Shattering of Ro": "SOR-R2",
    "The Outer Brood": "TOB-R2",
    "Laurion's Song": "LS-R2",
    "Night of Shadows": "NoS-R2",
}

# Tier-code prefixes for GUI legend / cell remapping (newest first).
# Display form matches existing codes (SOR, TOB, LS, NoS) and Vanquisher-style
# short names for older expansions (ToL, CoV, …).
_GEAR_PREFIX_DISPLAY: dict[str, str] = {
    "fof": "FoF",
    "sor": "SOR",
    "tob": "TOB",
    "ls": "LS",
    "nos": "NoS",
    "tol": "ToL",
    "cov": "CoV",
    "tov": "ToV",
    "tbl": "TBL",
    "ros": "RoS",
    "eok": "EoK",
    "tbm": "TBM",
    "tds": "TDS",
    "cotf": "CotF",
    "rof": "RoF",
    "voa": "VoA",
    "hot": "HoT",
    "uf": "UF",
    "sod": "SoD",
    "sof": "SoF",
    "tbs": "TBS",
    "tss": "TSS",
    "por": "PoR",
    "dod": "DoD",
    "don": "DoN",
    "oow": "OoW",
    "god": "GoD",
    "ldon": "LDoN",
    "loy": "LoY",
    "pop": "PoP",
    "sol": "SoL",
    "sov": "SoV",
    "rok": "RoK",
}

_YEAR_OR_WIP_SUFFIX = re.compile(
    r"\s+\((?:\d{4}|WIP)\)\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TargetExpansionEntry:
    name: str
    year: int | None
    wip: bool = False

    @property
    def label(self) -> str:
        if self.wip:
            return f"{self.name} (WIP)"
        if self.year is not None:
            return f"{self.name} ({self.year})"
        return self.name


def target_expansion_entries() -> tuple[TargetExpansionEntry, ...]:
    """Full gearing list, newest first (Favors of Fortune is the newest).

    Use ``dropdown_payload()`` for the GUI Gear-up-to select (BiS-backed only).
    """
    return tuple(
        TargetExpansionEntry(name, year, wip=False)
        for name, year in EXPANSIONS_NEWEST_FIRST
    )


def dropdown_expansion_entries() -> tuple[TargetExpansionEntry, ...]:
    """Gear-up-to choices: Raid BiS expansions (minus excluded), newest first."""
    entries: list[TargetExpansionEntry] = []
    for name, year in EXPANSIONS_NEWEST_FIRST:
        if name not in RAID_BIS_BY_EXPANSION:
            continue
        if name in DROPDOWN_EXCLUDED_EXPANSIONS:
            continue
        entries.append(TargetExpansionEntry(name, year, wip=False))
    return tuple(entries)


def default_target_expansion() -> str:
    """Newest non-WIP expansion (Favors of Fortune today)."""
    for entry in target_expansion_entries():
        if not entry.wip:
            return entry.name
    return EXPANSIONS_NEWEST_FIRST[0][0]


def _strip_label_suffix(value: str) -> str:
    return _YEAR_OR_WIP_SUFFIX.sub("", (value or "").strip()).strip()


def normalize_target_expansion(value: object) -> str:
    """Resolve a dropdown / config value to a canonical expansion name."""
    if not isinstance(value, str) or not value.strip():
        return default_target_expansion()
    raw = value.strip()
    bare = _strip_label_suffix(raw)
    for entry in target_expansion_entries():
        if raw == entry.name or raw == entry.label or bare.casefold() == entry.name.casefold():
            return entry.name
    # Fall back through achievement-style labels (e.g. short codes via format path).
    labeled = format_expansion_label(bare)
    labeled_bare = _strip_label_suffix(labeled)
    for entry in target_expansion_entries():
        if labeled_bare.casefold() == entry.name.casefold():
            return entry.name
    return default_target_expansion()


def is_dropdown_expansion(name: str) -> bool:
    """True when the expansion appears in the Gear-up-to select."""
    normalized = normalize_target_expansion(name)
    return any(entry.name == normalized for entry in dropdown_expansion_entries())


def is_wip_expansion(name: str) -> bool:
    normalized = normalize_target_expansion(name)
    for entry in target_expansion_entries():
        if entry.name == normalized:
            return entry.wip
    return False


def format_target_expansion_label(name: str) -> str:
    normalized = normalize_target_expansion(name)
    for entry in target_expansion_entries():
        if entry.name == normalized:
            return entry.label
    return format_expansion_label(normalized)


def _rank_map() -> dict[str, int]:
    """Lower rank = newer. Favors of Fortune is the newest."""
    ranks: dict[str, int] = {}
    for index, entry in enumerate(target_expansion_entries()):
        ranks[entry.name.casefold()] = index
    return ranks


def expansion_rank(name: str) -> int | None:
    bare = _strip_label_suffix(name)
    ranks = _rank_map()
    key = bare.casefold()
    if key in ranks:
        return ranks[key]
    # Short codes (SoR / ToB / sor) and aliases used by Unmade Gear / dumps.
    from inventory_parser.achievement_parser import _canonical_expansion_name

    canon = _canonical_expansion_name(bare)
    if canon is not None:
        if canon.casefold() in ranks:
            return ranks[canon.casefold()]
        if canon == FOF_NAME:
            return ranks.get(FOF_NAME.casefold())
    # Try format_expansion_label canonicalization without importing private helpers.
    labeled = _strip_label_suffix(format_expansion_label(bare))
    return ranks.get(labeled.casefold())


def is_newer_than(candidate: str, target: str) -> bool:
    """True when candidate expansion is strictly newer than the target."""
    cand_rank = expansion_rank(candidate)
    target_rank = expansion_rank(target)
    if cand_rank is None or target_rank is None:
        return False
    return cand_rank < target_rank


def is_at_or_before(candidate: str, target: str) -> bool:
    return not is_newer_than(candidate, target)


# Anniversary / Advanced weights under Gear tier colors.
AUG_OPTIONS_MIN_EXPANSION = "Laurion's Song"


def shows_aug_options(target: str) -> bool:
    """True when Gear-up-to is Laurion's Song or later (show Aug options UI)."""
    return not is_newer_than(AUG_OPTIONS_MIN_EXPANSION, target)


def expansions_at_or_before(target: str) -> tuple[str, ...]:
    target_name = normalize_target_expansion(target)
    target_rank = expansion_rank(target_name)
    if target_rank is None:
        return tuple(e.name for e in target_expansion_entries() if not e.wip)
    out: list[str] = []
    for entry in target_expansion_entries():
        rank = expansion_rank(entry.name)
        if rank is not None and rank >= target_rank:
            out.append(entry.name)
    return tuple(out)


def current_raid_tier_code(target: str) -> str | None:
    return CURRENT_RAID_TIER_BY_EXPANSION.get(normalize_target_expansion(target))


def _expansion_name_to_gear_prefix() -> dict[str, str]:
    """Canonical expansion name → tier-code prefix (e.g. Terror of Luclin → ToL)."""
    from inventory_parser.achievement_parser import _EXPANSION_ABBREVS

    out: dict[str, str] = {FOF_NAME: _GEAR_PREFIX_DISPLAY["fof"]}
    for slug, name in _EXPANSION_ABBREVS.items():
        display = _GEAR_PREFIX_DISPLAY.get(slug)
        if display is None:
            continue
        out[name] = display
    # Prefer prefixes taken from real gear tier codes when available.
    for name, code in CURRENT_RAID_TIER_BY_EXPANSION.items():
        if "-" in code:
            out[name] = code.split("-", 1)[0]
    return out


def gear_tier_prefix_for_expansion(target: str) -> str:
    """Tier-code prefix used for legend labels / remapping for ``target``."""
    name = normalize_target_expansion(target)
    mapped = _expansion_name_to_gear_prefix().get(name)
    if mapped:
        return mapped
    # Any unknown entry falls back to SoR theme codes.
    return "SOR"


def gear_tier_prefix_order() -> tuple[str, ...]:
    """Newest-first prefixes for previous-expansion (orange) lookup."""
    prefixes: list[str] = []
    seen: set[str] = set()
    for entry in target_expansion_entries():
        prefix = gear_tier_prefix_for_expansion(entry.name)
        if prefix in seen:
            continue
        seen.add(prefix)
        prefixes.append(prefix)
    return tuple(prefixes)


def raid_bis_config(target: str) -> dict[str, str] | None:
    """Raid BiS host config for Gear-up-to expansions (None for WIP / unknown)."""
    name = normalize_target_expansion(target)
    if is_wip_expansion(name):
        return None
    return RAID_BIS_BY_EXPANSION.get(name)


# Display abbrevs for BiS tab / Excel sheet titles.
_RAID_BIS_ABBREV_DISPLAY: dict[str, str] = {
    "fof": "FoF",
    "sor": "SoR",
    "tob": "ToB",
    "ls": "LS",
    "nos": "NoS",
    "tol": "ToL",
    "cov": "CoV",
    "tov": "ToV",
    "tbl": "TBL",
    "ros": "RoS",
    "eok": "EoK",
    "tbm": "TBM",
    "tds": "TDS",
    "cotf": "CotF",
    "rof": "RoF",
    "voa": "VoA",
    "hot": "HoT",
    "tss": "TSS",
}


def raid_bis_abbrev(target: str) -> str:
    """Short expansion label for BiS sheet/nav titles (e.g. SoR, ToB)."""
    cfg = raid_bis_config(target)
    slug = str((cfg or {}).get("slug") or "sor").casefold()
    return _RAID_BIS_ABBREV_DISPLAY.get(slug, slug.upper())


def raid_bis_expansions_for_target(target: str) -> list[str]:
    """Scrapable raid expansions at or before Gear-up-to (newest first)."""
    return [name for name in expansions_at_or_before(target) if raid_bis_config(name)]


def previous_raid_bis_expansion(target: str) -> str | None:
    """One step older Raid BiS expansion than Gear-up-to, or None if none."""
    expansions = raid_bis_expansions_for_target(target)
    if len(expansions) < 2:
        return None
    return expansions[1]


def dropdown_payload() -> list[dict]:
    """JSON-friendly list for the GUI Gear-up-to select (FoF + BiS expansions)."""
    return [
        {
            "name": entry.name,
            "label": entry.label,
            "year": entry.year,
            "wip": entry.wip,
            "augOptions": shows_aug_options(entry.name),
        }
        for entry in dropdown_expansion_entries()
    ]


def save_target_expansion(value: object) -> str:
    path = settings_store.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = settings_store.load_settings()
    normalized = normalize_target_expansion(value)
    if not is_dropdown_expansion(normalized):
        normalized = default_target_expansion()
    settings["target_expansion"] = normalized
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return normalized


def saved_target_expansion() -> str:
    name = normalize_target_expansion(
        settings_store.load_settings().get("target_expansion")
    )
    # Prefs for expansions not in the Gear-up-to list fall back to default.
    if not is_dropdown_expansion(name):
        return default_target_expansion()
    return name
