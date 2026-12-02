"""Favors of Fortune Type 7 list (EQ Resource saved search ``searchid=519279``).

For the Favors of Fortune target the best aug from this list is placed first.
It is Lore or Lore Equipped, so it blocks itself and every aug in the same Lore
Equipped Group. The other slots are filled from the older Type 7/8 catalog
(the FoF rows are skipped there).
"""

from __future__ import annotations

from collections.abc import Iterable

from inventory_parser.slot2_augs.eqresource_augs import USER_AGENT, resolve_eqresource_augs
from inventory_parser.slot2_augs.profiles import ProfileId
from inventory_parser.slot2_augs.raidloot import AugCandidate, is_type78_aug

FOF_TARGET_NAME = "Favors of Fortune"
FOF_TYPE7_URL = "https://items.eqresource.com/itemsearch.php?searchid=519279"
FOF_TYPE7_PAGE_URL = FOF_TYPE7_URL + "&page={page}"


def is_fof_target(target_expansion: str | None) -> bool:
    return (target_expansion or "").strip().casefold() == FOF_TARGET_NAME.casefold()


def fetch_fof_type7_rows(
    *,
    html_by_page: dict[int, str] | None = None,
    allow_network: bool = True,
):
    """Search rows (item id, name, stats) from the FoF Type 7 saved search."""
    from inventory_parser.http_fetch import http_get_text
    from inventory_parser.type18_augs.catalog import fetch_paginated_search_rows

    overrides = html_by_page or {}

    def fetch_page(page: int) -> str:
        if page in overrides:
            return overrides[page]
        if not allow_network:
            raise ValueError("FoF Type 7 search HTML override missing for offline fetch")
        url = FOF_TYPE7_URL if page == 1 else FOF_TYPE7_PAGE_URL.format(page=page)
        return http_get_text(url, timeout=45.0, user_agent=USER_AGENT)

    return fetch_paginated_search_rows(fetch_page=fetch_page)


def fetch_fof_type7_augs(
    profile: ProfileId,
    *,
    html_by_page: dict[int, str] | None = None,
    item_html_by_id: dict[int, str] | None = None,
    allow_network: bool = True,
) -> list[AugCandidate]:
    """FoF Type 7 augs with stats, slot restrictions, Lore and Lore Equipped Group."""
    rows = fetch_fof_type7_rows(html_by_page=html_by_page, allow_network=allow_network)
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
    """Older catalog without any FoF rows (so FoF is only used for the one best pick)."""
    fof_ids = {a.item_id for a in fof_augs}
    return [a for a in catalog if a.item_id not in fof_ids]
