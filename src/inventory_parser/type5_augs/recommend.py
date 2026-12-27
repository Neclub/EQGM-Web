"""Type 5 recommendations from the EQ Resource Type 5 saved search.

The best aug for a class is the one with the highest focus heroic stat
(HDex, HInt, or HWis from the class profile).

* Not Lore: recommend it for every Type 5 slot.
* Lore (or Lore Equipped): only one can be worn. Recommend it for one slot,
  then fill every other slot with the best non-Lore aug for the same stat.

Report generation prefers ``%LOCALAPPDATA%\\EQGM\\fof_type5_catalog.json``
(stats + Lore; seeded from EQGM-Web ``cache-latest``) so the saved search URL
is not fetched at runtime. Refresh catalogs with **EQ Item Scraper** (Push to
EQGM-Web); desktop EQGM re-seeds on Generate Report / Clear Cache.
"""

from __future__ import annotations

import json
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from inventory_parser.generate_log import record_cache
from inventory_parser.slot2_augs.aug_stats import clean_stats
from inventory_parser.slot2_augs.eqresource_augs import (
    EQRESOURCE_ITEM_URL,
    USER_AGENT,
    parse_eqresource_lore_flag,
    parse_eqresource_lore_group,
    parse_eqresource_prestige_flag,
)
from inventory_parser.slot2_augs.eqresource_search import EqrSearchRow
from inventory_parser.slot2_augs.paths import appdata_dir
from inventory_parser.slot2_augs.profiles import PROFILE_FOCUS_STAT, profile_for_class

# EQ Resource saved search for Favors of Fortune Type 5 augs.
TYPE5_CATALOG_URL = "https://items.eqresource.com/itemsearch.php?searchid=519280"
TYPE5_CATALOG_PAGE_URL = TYPE5_CATALOG_URL + "&page={page}"
TYPE5_CATALOG_FILENAME = "fof_type5_catalog.json"


def type5_catalog_path() -> Path:
    return appdata_dir() / TYPE5_CATALOG_FILENAME


@dataclass(frozen=True)
class Type5CatalogAug:
    """One aug from the Type 5 saved search."""

    item_id: int
    name: str
    stats: dict[str, int] = field(default_factory=dict)
    lore: bool = False
    lore_group: str | None = None
    prestige: bool = False


@dataclass(frozen=True)
class Type5Pick:
    """Recommended aug for one Type 5 slot."""

    item_id: int
    name: str
    stats: dict[str, int] = field(default_factory=dict)


def focus_stat_for_class(class_abbr: str | None) -> str:
    """hdex / hint / hwis for the class (melee default hdex)."""
    profile = profile_for_class(class_abbr) or "dex"
    return PROFILE_FOCUS_STAT[profile]


def _rank_key(aug: Type5CatalogAug, focus_stat: str) -> tuple:
    stats = aug.stats or {}
    heroic_total = sum(
        int(stats.get(k, 0) or 0)
        for k in ("hstr", "hsta", "hint", "hwis", "hagi", "hdex", "hcha")
    )
    return (
        -int(stats.get(focus_stat, 0) or 0),
        -heroic_total,
        aug.name.casefold(),
    )


def best_augs_for_stat(
    catalog: list[Type5CatalogAug], focus_stat: str
) -> list[Type5CatalogAug]:
    """Catalog augs with a positive focus stat, best first."""
    usable = [a for a in catalog if int((a.stats or {}).get(focus_stat, 0) or 0) > 0]
    return sorted(usable, key=lambda a: _rank_key(a, focus_stat))


def recommend_type5_slots(
    slot_keys: list[str],
    catalog: list[Type5CatalogAug],
    class_abbr: str | None,
    *,
    lore_home_slot: str | None = None,
    skip_slots: frozenset[str] = frozenset(),
) -> dict[str, Type5Pick | None]:
    """Pick a Type 5 aug for each slot key.

    ``lore_home_slot`` is where the best Lore aug should sit (for example the slot
    that already wears it). When it is missing, the first fillable slot is used.
    ``skip_slots`` (Vanquisher augs) get no recommendation.
    """
    result: dict[str, Type5Pick | None] = {key: None for key in slot_keys}
    fillable = [key for key in slot_keys if key not in skip_slots]
    if not fillable or not catalog:
        return result

    stat = focus_stat_for_class(class_abbr)
    ranked = best_augs_for_stat(catalog, stat)
    if not ranked:
        return result

    best = ranked[0]
    non_lore = [a for a in ranked if not a.lore]

    def pick(aug: Type5CatalogAug) -> Type5Pick:
        return Type5Pick(item_id=aug.item_id, name=aug.name, stats=dict(aug.stats))

    if not best.lore:
        for key in fillable:
            result[key] = pick(best)
        return result

    home = lore_home_slot if lore_home_slot in fillable else fillable[0]
    result[home] = pick(best)
    filler = non_lore[0] if non_lore else None
    for key in fillable:
        if key == home:
            continue
        result[key] = pick(filler) if filler is not None else None
    return result


def lore_home_slot_for_catalog_aug(
    current_by_slot: dict[str, int | None],
    catalog: list[Type5CatalogAug],
    class_abbr: str | None,
) -> str | None:
    """Slot that already wears this class's best Lore aug, if any."""
    stat = focus_stat_for_class(class_abbr)
    ranked = best_augs_for_stat(catalog, stat)
    if not ranked or not ranked[0].lore:
        return None
    best_id = ranked[0].item_id
    for slot, item_id in current_by_slot.items():
        if item_id == best_id:
            return slot
    return None


def _http_get(url: str, timeout: float = 45.0) -> str:
    from inventory_parser.http_fetch import http_get_text

    return http_get_text(url, timeout=timeout, user_agent=USER_AGENT)


def _parse_type5_catalog_payload(data: object) -> tuple[Type5CatalogAug, ...]:
    if not isinstance(data, dict):
        return ()
    raw = data.get("augs")
    if not isinstance(raw, list):
        return ()
    out: list[Type5CatalogAug] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            item_id = int(entry["item_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if item_id <= 0:
            continue
        lore_group = entry.get("lore_group")
        out.append(
            Type5CatalogAug(
                item_id=item_id,
                name=str(entry.get("name") or f"Item {item_id}"),
                stats=clean_stats(entry.get("stats") or {}),
                lore=bool(entry.get("lore")),
                lore_group=str(lore_group) if lore_group else None,
                prestige=bool(entry.get("prestige")),
            )
        )
    return tuple(out)


@lru_cache(maxsize=1)
def load_cached_type5_catalog() -> tuple[Type5CatalogAug, ...]:
    """Augs from AppData ``fof_type5_catalog.json`` (empty when missing/invalid)."""
    path = type5_catalog_path()
    if not path.is_file():
        return ()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return ()
    return _parse_type5_catalog_payload(data)


def load_bundled_type5_catalog() -> tuple[Type5CatalogAug, ...]:
    """Compatibility alias for :func:`load_cached_type5_catalog`."""
    return load_cached_type5_catalog()


def fetch_type5_search_rows(
    *,
    html_by_page: dict[int, str] | None = None,
    allow_network: bool = True,
) -> list[EqrSearchRow]:
    """Load the Type 5 saved search (all pages). Live fetch only (no bundle)."""
    from inventory_parser.type18_augs.catalog import fetch_paginated_search_rows

    overrides = html_by_page or {}

    def fetch_page(page: int) -> str:
        if page in overrides:
            return overrides[page]
        if not allow_network:
            raise ValueError("Type 5 search HTML override missing for offline fetch")
        if page == 1:
            return _http_get(TYPE5_CATALOG_URL)
        return _http_get(TYPE5_CATALOG_PAGE_URL.format(page=page))

    return fetch_paginated_search_rows(fetch_page=fetch_page)


def build_type5_catalog(
    rows: list[EqrSearchRow],
    *,
    item_html_by_id: dict[int, str] | None = None,
    allow_network: bool = True,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[Type5CatalogAug]:
    """Attach the LORE flag (read from each item page) to the search rows."""
    overrides = item_html_by_id or {}
    out: list[Type5CatalogAug] = []
    total = len(rows)
    for index, row in enumerate(rows, start=1):
        html = overrides.get(row.item_id)
        if html is None and allow_network:
            try:
                html = _http_get(EQRESOURCE_ITEM_URL.format(item_id=row.item_id))
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                html = None
        lore = parse_eqresource_lore_flag(html or "")
        group = parse_eqresource_lore_group(html or "") if html else None
        prestige = parse_eqresource_prestige_flag(html or "") if html else False
        out.append(
            Type5CatalogAug(
                item_id=row.item_id,
                name=row.name,
                stats=dict(row.stats),
                lore=lore,
                lore_group=group,
                prestige=prestige,
            )
        )
        if on_progress is not None:
            on_progress(index, total)
    return out


def fetch_type5_catalog(
    *,
    html_by_page: dict[int, str] | None = None,
    item_html_by_id: dict[int, str] | None = None,
    allow_network: bool = True,
    prefer_bundled: bool = True,
    prefer_cached: bool | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[Type5CatalogAug]:
    """Type 5 catalog with stats and LORE flags (empty list when it cannot load)."""
    use_overrides = html_by_page is not None or item_html_by_id is not None
    use_cache = prefer_bundled if prefer_cached is None else prefer_cached
    if use_cache and not use_overrides:
        cached = list(load_cached_type5_catalog())
        if cached:
            record_cache("Type 5 catalog")
            if on_progress is not None:
                on_progress(len(cached), len(cached))
            return cached

    rows = fetch_type5_search_rows(html_by_page=html_by_page, allow_network=allow_network)
    return build_type5_catalog(
        rows,
        item_html_by_id=item_html_by_id,
        allow_network=allow_network,
        on_progress=on_progress,
    )
