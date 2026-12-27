"""Favors of Fortune Type 7 list (EQ Resource saved search ``searchid=519279``).

For the Favors of Fortune target this list is merged into the Type 7/8 catalog.
Ideal loadout assignment can recommend every lore-safe FoF aug: plain Lore items
may each be used once, and only one aug from each Lore Equipped Group is kept.
Slots that still need a piece after those claims fall back to the older catalog.

Report generation prefers ``%LOCALAPPDATA%\\EQGM\\fof_type7_catalog.json``
(seeded from EQGM-Web ``cache-latest``) so the saved search URL is not fetched
at runtime. Refresh catalogs with **EQ Item Scraper** (Push to EQGM-Web);
desktop EQGM re-seeds on Generate Report / Clear Cache.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from inventory_parser.generate_log import record_cache
from inventory_parser.slot2_augs.aug_stats import clean_stats, legacy_from_stats
from inventory_parser.slot2_augs.eqresource_augs import USER_AGENT, resolve_eqresource_augs
from inventory_parser.slot2_augs.eqresource_search import EqrSearchRow
from inventory_parser.slot2_augs.paths import appdata_dir
from inventory_parser.slot2_augs.profiles import ProfileId
from inventory_parser.slot2_augs.raidloot import (
    AugCandidate,
    _candidate_from_dict,
    enrich_aug_from_donor,
    is_type78_aug,
)

FOF_TARGET_NAME = "Favors of Fortune"
FOF_TYPE7_URL = "https://items.eqresource.com/itemsearch.php?searchid=519279"
FOF_TYPE7_PAGE_URL = FOF_TYPE7_URL + "&page={page}"
FOF_TYPE7_CATALOG_FILENAME = "fof_type7_catalog.json"


def is_fof_target(target_expansion: str | None) -> bool:
    return (target_expansion or "").strip().casefold() == FOF_TARGET_NAME.casefold()


def fof_type7_catalog_path() -> Path:
    return appdata_dir() / FOF_TYPE7_CATALOG_FILENAME


def _load_cached_payload() -> dict:
    path = fof_type7_catalog_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=1)
def load_cached_fof_type7_rows() -> tuple[EqrSearchRow, ...]:
    """Search-style rows from AppData JSON (from ``augs`` or legacy ``rows``)."""
    data = _load_cached_payload()
    raw = data.get("augs")
    if not isinstance(raw, list):
        raw = data.get("rows")
    if not isinstance(raw, list):
        return ()
    out: list[EqrSearchRow] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            item_id = int(entry["item_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if item_id <= 0:
            continue
        out.append(
            EqrSearchRow(
                item_id=item_id,
                name=str(entry.get("name") or f"Item {item_id}"),
                stats=clean_stats(entry.get("stats") or {}),
            )
        )
    return tuple(out)


@lru_cache(maxsize=4)
def load_cached_fof_type7_augs(profile: ProfileId) -> tuple[AugCandidate, ...]:
    """Hydrated Type 7/8 candidates from AppData JSON for ``profile``."""
    data = _load_cached_payload()
    raw = data.get("augs")
    if not isinstance(raw, list):
        return ()
    out: list[AugCandidate] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            aug = _candidate_from_dict(entry, profile)
        except (KeyError, TypeError, ValueError):
            continue
        if aug is None or not is_type78_aug(aug, require_known=True):
            continue
        # Stored focus_heroic is from the scrape profile; always retag from stats.
        focus, ac, hp, atk = legacy_from_stats(aug.stats or {}, profile)
        out.append(
            replace(
                aug,
                profile=profile,
                focus_heroic=focus,
                ac=ac or aug.ac,
                hp=hp or aug.hp,
                atk=atk or aug.atk,
            )
        )
    # Thin catalog dumps omit wear slots and combat stats (Spell Damage, etc.).
    # Merge item-page cache so class weights and slot checks both work.
    donors = (
        resolve_eqresource_augs([a.item_id for a in out], profile, allow_network=False)
        if out
        else {}
    )
    return tuple(
        enrich_aug_from_donor(a, donors.get(a.item_id), profile) for a in out
    )


def load_bundled_fof_type7_rows() -> tuple[EqrSearchRow, ...]:
    """Compatibility alias for :func:`load_cached_fof_type7_rows`."""
    return load_cached_fof_type7_rows()


def load_bundled_fof_type7_augs(profile: ProfileId) -> tuple[AugCandidate, ...]:
    """Compatibility alias for :func:`load_cached_fof_type7_augs`."""
    return load_cached_fof_type7_augs(profile)


def fetch_fof_type7_rows(
    *,
    html_by_page: dict[int, str] | None = None,
    allow_network: bool = True,
    prefer_bundled: bool = True,
) -> list[EqrSearchRow]:
    """Search rows (item id, name, stats) from the FoF Type 7 saved search."""
    from inventory_parser.http_fetch import http_get_text
    from inventory_parser.type18_augs.catalog import fetch_paginated_search_rows

    overrides = html_by_page or {}
    if overrides:
        prefer_bundled = False

    if prefer_bundled:
        cached = list(load_cached_fof_type7_rows())
        if cached:
            record_cache("FoF Type 7 catalog")
            return cached

    def fetch_page(page: int) -> str:
        if page in overrides:
            return overrides[page]
        if not allow_network:
            raise ValueError("FoF Type 7 search HTML override missing for offline fetch")
        url = FOF_TYPE7_URL if page == 1 else FOF_TYPE7_PAGE_URL.format(page=page)
        return http_get_text(url, timeout=45.0, user_agent=USER_AGENT)

    return fetch_paginated_search_rows(fetch_page=fetch_page)


def _needs_combat_stat_enrichment(aug: AugCandidate) -> bool:
    """True when body stats exist but Spell Damage / Heal / ATK / CV are all absent."""
    st = aug.effective_stats()
    has_body = any(st.get(k) for k in ("ac", "hp", "mana", "hint", "hwis", "hdex"))
    has_combat = any(
        st.get(k) for k in ("spell_damage", "heal_amount", "clairvoyance", "atk")
    )
    return bool(has_body and not has_combat)


def fetch_fof_type7_augs(
    profile: ProfileId,
    *,
    html_by_page: dict[int, str] | None = None,
    item_html_by_id: dict[int, str] | None = None,
    allow_network: bool = True,
    prefer_bundled: bool = True,
) -> list[AugCandidate]:
    """FoF Type 7 augs with stats, slot restrictions, Lore and Lore Equipped Group."""
    use_overrides = html_by_page is not None or item_html_by_id is not None
    if prefer_bundled and not use_overrides:
        cached = list(load_cached_fof_type7_augs(profile))
        if cached:
            record_cache("FoF Type 7 catalog")
            # Thin scraper dumps omit combat stats; refill from item pages when online.
            if allow_network:
                thin_ids = [
                    a.item_id for a in cached if _needs_combat_stat_enrichment(a)
                ]
                if thin_ids:
                    donors = resolve_eqresource_augs(
                        thin_ids, profile, allow_network=True
                    )
                    cached = [
                        enrich_aug_from_donor(a, donors.get(a.item_id), profile)
                        for a in cached
                    ]
            return cached

    rows = fetch_fof_type7_rows(
        html_by_page=html_by_page,
        allow_network=allow_network,
        prefer_bundled=prefer_bundled and not use_overrides,
    )
    hydrated = resolve_eqresource_augs(
        [r.item_id for r in rows],
        profile,
        html_overrides=item_html_by_id,
        name_hints={r.item_id: r.name for r in rows},
        allow_network=allow_network,
    )
    return [a for a in hydrated.values() if is_type78_aug(a)]


def drop_fof_rows(
    catalog: Iterable[AugCandidate], fof_augs: Iterable[AugCandidate]
) -> list[AugCandidate]:
    """Catalog without FoF item ids (so FoF list rows can replace older duplicates)."""
    fof_ids = {a.item_id for a in fof_augs}
    return [a for a in catalog if a.item_id not in fof_ids]
