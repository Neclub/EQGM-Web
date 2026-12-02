"""Cap export reports to a selected target expansion and older."""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable

from inventory_parser.achievement_report import AchievementReport
from inventory_parser.rune_inventory import RuneInventoryReport
from inventory_parser.spell_report import SpellRuneReport
from inventory_parser.target_expansion import is_newer_than, normalize_target_expansion
from inventory_parser.useful_spells import MissingUsefulSpellsReport


def _keep_expansion(value: str | None, target: str) -> bool:
    if not value:
        return True
    return not is_newer_than(value, target)


def keep_expansion(value: str | None, target: str) -> bool:
    """Public helper: True when value is empty/unknown or at/before target."""
    return _keep_expansion(value, normalize_target_expansion(target))


def filter_by_item_expansions(
    item_ids: Iterable[int],
    expansions: dict[int, str],
    target: str,
) -> set[int]:
    """Return item ids allowed under target (unknown expansion kept)."""
    target = normalize_target_expansion(target)
    allowed: set[int] = set()
    for item_id in item_ids:
        if _keep_expansion(expansions.get(item_id), target):
            allowed.add(item_id)
    return allowed


def cap_spell_report(report: SpellRuneReport | None, target: str) -> SpellRuneReport | None:
    if report is None:
        return None
    target = normalize_target_expansion(target)
    entries = [e for e in report.entries if _keep_expansion(e.expansion, target)]
    groups = tuple(g for g in report.expansion_groups if _keep_expansion(g.label, target))
    counts: dict[str, dict[str, dict[str, int]]] = {}
    for pk, by_exp in report.counts_by_persona.items():
        kept = {
            exp: tiers
            for exp, tiers in by_exp.items()
            if _keep_expansion(exp, target)
        }
        counts[pk] = kept
    return replace(
        report,
        entries=entries,
        expansion_groups=groups,
        counts_by_persona=counts,
    )


def cap_useful_spells_report(
    report: MissingUsefulSpellsReport | None, target: str
) -> MissingUsefulSpellsReport | None:
    if report is None:
        return None
    target = normalize_target_expansion(target)
    entries = [e for e in report.entries if _keep_expansion(e.expansion, target)]
    return replace(report, entries=entries)


def cap_rune_inventory_report(
    report: RuneInventoryReport | None, target: str
) -> RuneInventoryReport | None:
    if report is None:
        return None
    target = normalize_target_expansion(target)
    families = tuple(f for f in report.families if _keep_expansion(f.label, target))
    return replace(report, families=families)


def cap_achievement_report(
    report: AchievementReport | None, target: str
) -> AchievementReport | None:
    if report is None:
        return None
    target = normalize_target_expansion(target)
    return replace(
        report,
        missing_collections=[
            r for r in report.missing_collections if _keep_expansion(r.expansion, target)
        ],
        raid_achievements=[
            r for r in report.raid_achievements if _keep_expansion(r.expansion, target)
        ],
        quests=[r for r in report.quests if _keep_expansion(r.expansion, target)],
        hunters=[r for r in report.hunters if _keep_expansion(r.expansion, target)],
        summaries=[
            r for r in report.summaries if _keep_expansion(r.section, target)
        ],
        heroic_aas=[
            r for r in report.heroic_aas if _keep_expansion(r.expansion, target)
        ],
    )


def cap_unmade_entries(entries: list | None, target: str) -> list:
    """Drop Unmade Gear mats from expansions newer than Gear-up-to."""
    if not entries:
        return []
    target = normalize_target_expansion(target)
    return [e for e in entries if _keep_expansion(e.expansion, target)]


def cap_slot2_export(slot2, target: str):
    """Drop Type 7/8 recommendations tagged with a newer expansion."""
    if slot2 is None:
        return None
    from inventory_parser.slot2_augs.build import build_farm_list
    from inventory_parser.slot2_augs.compare import Slot2Comparison

    target = normalize_target_expansion(target)
    for ch in slot2.characters:
        updated: list[Slot2Comparison] = []
        for cmp_ in ch.comparisons:
            exp = cmp_.recommended_expansion
            if exp and is_newer_than(exp, target):
                new_status = cmp_.status
                if cmp_.status == "upgrade":
                    new_status = "bis" if cmp_.current_id else "empty"
                updated.append(
                    replace(
                        cmp_,
                        recommended_id=None,
                        recommended_name=None,
                        recommended_focus=None,
                        recommended_owned=None,
                        recommended_expansion=None,
                        craft_component_name=None,
                        craft_component_id=None,
                        craft_component_owned=None,
                        status=new_status,
                        note="Beyond selected expansion",
                        stat_deltas=None,
                    )
                )
            else:
                updated.append(cmp_)
        ch.comparisons = updated
    slot2.farm_list = [
        entry
        for entry in build_farm_list(slot2.characters, slot2.roster)
        if _keep_expansion(entry.expansion, target)
    ]
    return slot2


def cap_type5_export(type5, target: str):
    """Type 5 is equipped display — keep rows; blank expansion when newer than target."""
    if type5 is None:
        return None
    target = normalize_target_expansion(target)
    for ch in type5.characters:
        for i, slot in enumerate(ch.slots):
            if slot.expansion and is_newer_than(slot.expansion, target):
                ch.slots[i] = replace(
                    slot,
                    expansion=None,
                    expansion_url=None,
                    expansion_title=None,
                )
    return type5


def cap_type18_export(type18, target: str, expansions: dict[int, str] | None = None):
    """Safety net for Type 18/19 when an expansion map is provided.

    Primary filtering happens in ``build_type18_export``. Without ``expansions``,
    this is a no-op (unknown-keep policy already applied upstream).
    """
    if type18 is None:
        return None
    if not expansions:
        return type18

    target = normalize_target_expansion(target)
    entries = [
        e
        for e in type18.entries
        if _keep_expansion(expansions.get(e.item_id), target)
    ]
    from inventory_parser.type18_augs.suggestions import build_class_suggestions

    type18.entries = entries
    type18.suggestions = build_class_suggestions(
        entries, class_abbrs=getattr(type18, "team_class_abbrs", None) or []
    )
    type18.categories = sorted(
        {e.category for e in entries},
        key=lambda c: c.casefold(),
    )
    return type18
