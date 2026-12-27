"""Build Raid BiS export data from a parsed team gear report."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from inventory_parser.gear_mode import (
    DEFAULT_GEAR_MODE,
    bis_section_title,
    normalize_gear_mode,
)
from inventory_parser.output_paths import default_export_prefix_from_report
from inventory_parser.raid_bis.catalog import fetch_catalog
from inventory_parser.raid_bis.compare import (
    CharacterRaidBis,
    collect_paperdoll_icon_ids,
    compare_character,
    merge_previous_expansion_ears,
    missing_paperdoll_icons,
    resolve_equipped_stats,
)
from inventory_parser.raid_bis.models import RaidBisCatalog, RaidVendorCatalog
from inventory_parser.slot2_augs.build import report_progress
from inventory_parser.team_report import TeamGearReport

ProgressFn = Callable[[dict], None]


@dataclass
class RaidBisExport:
    catalog: RaidBisCatalog
    characters: list[CharacterRaidBis] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    export_prefix: str = "Team"
    icon_data_uris: dict[str, str] = field(default_factory=dict)
    expansion: str = ""
    previous_expansion: str = ""
    previous_vendor: RaidVendorCatalog | None = None
    previous_ear_ids: frozenset[int] = field(default_factory=frozenset)
    gear_mode: str = DEFAULT_GEAR_MODE


def build_raid_bis_export(
    team: TeamGearReport,
    *,
    on_progress: ProgressFn | None = None,
    allow_network: bool = True,
    html_overrides: dict[str, str] | None = None,
    item_html_by_id: dict[int, str] | None = None,
    hydrate: bool = True,
    embed_icons: bool = True,
    expansion: str | None = None,
    gear_mode: str | None = None,
) -> RaidBisExport:
    """Fetch the BiS catalog for the selected gear mode and compare equipped gear."""
    from inventory_parser.target_expansion import (
        default_target_expansion,
        normalize_target_expansion,
        previous_raid_bis_expansion,
        raid_bis_abbrev,
    )

    mode = normalize_gear_mode(gear_mode)
    section = bis_section_title(mode)
    expansion_name = normalize_target_expansion(expansion or default_target_expansion())
    abbrev = raid_bis_abbrev(expansion_name)
    warnings: list[str] = []
    last_catalog_msg = [f"{section} ({abbrev}): Fetching from EQ Resource…"]

    # Previous-expansion ears and raid vendor are raid-mode only.
    previous_name = ""
    if mode == "raid":
        previous_name = previous_raid_bis_expansion(expansion_name) or ""
    # Keep catalog progress monotonic: current first, then previous-expansion ears.
    catalog_end = 0.28 if previous_name else 0.35

    def _catalog_status(message: str, done: int = 0, total: int = 1) -> None:
        labeled = (
            message
            if message.startswith(section)
            else f"{section} ({abbrev}): {message}"
        )
        last_catalog_msg[0] = labeled
        report_progress(on_progress, labeled, 0.0, catalog_end, done, max(total, 1))

    catalog = fetch_catalog(
        allow_network=allow_network,
        html_overrides=html_overrides,
        item_html_by_id=item_html_by_id,
        hydrate=hydrate,
        on_status=_catalog_status if on_progress else None,
        expansion=expansion_name,
        gear_mode=mode,
    )
    report_progress(on_progress, last_catalog_msg[0], 0.0, catalog_end, 1, 1)
    if catalog.warning:
        warnings.append(catalog.warning)

    previous_vendor: RaidVendorCatalog | None = None
    previous_ear_ids: frozenset[int] = frozenset()
    if previous_name:
        prev_abbrev = raid_bis_abbrev(previous_name)

        def _prev_status(message: str, done: int = 0, total: int = 1) -> None:
            labeled = (
                message
                if message.startswith(section)
                else f"{section} ({prev_abbrev} ears): {message}"
            )
            report_progress(on_progress, labeled, catalog_end, 0.35, done, max(total, 1))

        # Previous expansion uses its own cache; do not reuse current html_overrides.
        previous_catalog = fetch_catalog(
            allow_network=allow_network,
            html_overrides=None,
            item_html_by_id=item_html_by_id,
            hydrate=hydrate,
            on_status=_prev_status if on_progress else None,
            expansion=previous_name,
            gear_mode=mode,
        )
        report_progress(
            on_progress,
            f"{section} ({prev_abbrev} ears): Catalog ready",
            catalog_end,
            0.35,
            1,
            1,
        )
        if previous_catalog.warning:
            warnings.append(
                f"Previous-expansion ears ({prev_abbrev}): {previous_catalog.warning}"
            )
        previous_vendor = previous_catalog.vendor
        previous_ear_ids = merge_previous_expansion_ears(
            catalog.items, previous_catalog.items
        )

    def _equip_status(message: str, done: int = 0, total: int = 1) -> None:
        report_progress(on_progress, message, 0.35, 0.42, done, max(total, 1))

    equipped = resolve_equipped_stats(
        team.characters,
        catalog.items,
        item_html_by_id=item_html_by_id,
        allow_network=allow_network and not html_overrides,
        on_status=_equip_status if on_progress else None,
    )
    characters: list[CharacterRaidBis] = []
    n = max(len(team.characters), 1)
    for i, ch in enumerate(team.characters, start=1):
        characters.append(
            compare_character(
                ch,
                catalog.items,
                equipped_stats=equipped,
                vendor=catalog.vendor if mode == "raid" else None,
                previous_ear_ids=previous_ear_ids,
                previous_vendor=previous_vendor if mode == "raid" else None,
                gear_mode=mode,
            )
        )
        report_progress(
            on_progress,
            f"{section} ({abbrev}): Comparing equipped gear… ({i}/{len(team.characters)})",
            0.42,
            0.82,
            i,
            n,
        )

    icon_data_uris: dict[str, str] = {}
    if embed_icons:
        from inventory_parser.raid_bis.icons import collect_icon_data_uris

        icon_ids = collect_paperdoll_icon_ids(characters)
        if catalog.vendor and catalog.vendor.currency_icon_id:
            icon_ids.add(str(catalog.vendor.currency_icon_id).strip())
        if previous_vendor and previous_vendor.currency_icon_id:
            icon_ids.add(str(previous_vendor.currency_icon_id).strip())
        for ch in characters:
            for slot in ch.slots:
                if slot.vendor_currency_icon_id:
                    icon_ids.add(str(slot.vendor_currency_icon_id).strip())

        last_icon_msg = ["Using cached item icons…"]

        def _icon_status(message: str, done: int = 0, total: int = 1) -> None:
            last_icon_msg[0] = message
            report_progress(on_progress, message, 0.82, 0.95, done, max(total, 1))

        icon_data_uris = collect_icon_data_uris(
            icon_ids,
            allow_network=allow_network and not html_overrides,
            on_status=_icon_status if on_progress else None,
        )
        if icon_ids:
            report_progress(on_progress, last_icon_msg[0], 0.82, 0.95, 1, 1)
        warnings.extend(
            missing_paperdoll_icons(
                characters, icon_data_uris, require_embedded=True
            )
        )

    prefix = default_export_prefix_from_report(team)
    return RaidBisExport(
        catalog=catalog,
        characters=characters,
        warnings=warnings,
        export_prefix=prefix,
        icon_data_uris=icon_data_uris,
        expansion=expansion_name,
        previous_expansion=previous_name,
        previous_vendor=previous_vendor,
        previous_ear_ids=previous_ear_ids,
        gear_mode=mode,
    )
