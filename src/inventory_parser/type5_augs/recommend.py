"""Type 5 recommendations from the EQ Resource Type 5 saved search.

The best aug for a class is the one with the highest focus heroic stat
(HDex, HInt, or HWis from the class profile).

* Not Lore: recommend it for every Type 5 slot.
* Lore (or Lore Equipped): only one can be worn. Recommend it for one slot,
  then fill every other slot with the best non-Lore aug for the same stat.
"""

from __future__ import annotations

import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, field

from inventory_parser.slot2_augs.eqresource_augs import (
    EQRESOURCE_ITEM_URL,
    USER_AGENT,
    parse_eqresource_lore_flag,
    parse_eqresource_lore_group,
)
from inventory_parser.slot2_augs.eqresource_search import EqrSearchRow
from inventory_parser.slot2_augs.profiles import PROFILE_FOCUS_STAT, profile_for_class

# EQ Resource saved search for Favors of Fortune Type 5 augs.
TYPE5_CATALOG_URL = "https://items.eqresource.com/itemsearch.php?searchid=519280"
TYPE5_CATALOG_PAGE_URL = TYPE5_CATALOG_URL + "&page={page}"


@dataclass(frozen=True)
class Type5CatalogAug:
    """One aug from the Type 5 saved search."""

    item_id: int
    name: str
    stats: dict[str, int] = field(default_factory=dict)
    lore: bool = False
    lore_group: str | None = None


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


def fetch_type5_search_rows(
    *,
    html_by_page: dict[int, str] | None = None,
    allow_network: bool = True,
) -> list[EqrSearchRow]:
    """Load the Type 5 saved search (all pages)."""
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
        out.append(
            Type5CatalogAug(
                item_id=row.item_id,
                name=row.name,
                stats=dict(row.stats),
                lore=lore,
                lore_group=group,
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
    on_progress: Callable[[int, int], None] | None = None,
) -> list[Type5CatalogAug]:
    """Type 5 catalog with stats and LORE flags (empty list when it cannot load)."""
    rows = fetch_type5_search_rows(html_by_page=html_by_page, allow_network=allow_network)
    return build_type5_catalog(
        rows,
        item_html_by_id=item_html_by_id,
        allow_network=allow_network,
        on_progress=on_progress,
    )
