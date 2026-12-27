"""Fetch and parse Gear-up-to expansion raid armor/jewelry from EQ Resource."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from inventory_parser.raid_bis.models import (
    ALL_CLASS_ABBRS,
    ARMOR_SLOT_HEADERS,
    JEWELRY_TYPE_SLOTS,
    RAIDGEAR_TIER_QUERIES,
    WEAPON_TYPE_SLOTS,
    RaidBisCatalog,
    RaidGearCandidate,
    RaidVendorCatalog,
)
from inventory_parser.raid_bis.vendor import (
    parse_raidvendor_html,
    vendor_catalog_from_dict,
    vendor_catalog_to_dict,
)
from inventory_parser.slot2_augs.aug_stats import clean_stats, merge_stats
from inventory_parser.slot2_augs.chest_class import parse_eqresource_item_class_set
from inventory_parser.slot2_augs.eqresource_augs import (
    EQRESOURCE_ITEM_URL,
    USER_AGENT,
    _NAME_RE,
    _SLOT_RE,
    _allowed_from_eqr_slot_text,
    _stats_from_eqr_html,
    parse_eqresource_lore_group,
)
from inventory_parser.http_fetch import http_get_text
from inventory_parser.slot2_augs.paths import appdata_dir

CACHE_FILENAME = "raid_bis_catalog.json"
GROUP_CACHE_FILENAME = "group_bis_catalog.json"
ITEM_CACHE_FILENAME = "raid_bis_item_cache.json"
ITEM_CACHE_VERSION = 10
# Local caches written before lean statBlocks still ship as v9.
_ITEM_CACHE_MIGRATE_FROM_VERSION = 9
_CLASS_ALL_TOKEN = "ALL"
_CATALOG_FETCH_WORKERS = 6
# Defaults keep older call sites / tests on Shattering of Ro.
# Prefer www path — sor.eqresource.com often fails local DNS while this works.
RAIDARMOR_URL = "https://www.eqresource.com/sor/raidarmor.php"
RAIDGEAR_URL = "https://www.eqresource.com/sor/raidgear.php"
RAIDVENDOR_URL = "https://www.eqresource.com/sor/raidvendorgood.php"
_DEFAULT_EXPANSION = "Shattering of Ro"

StatusFn = Callable[[str, int, int], None]


def _emit_status(
    on_status: StatusFn | None,
    message: str,
    done: int = 0,
    total: int = 1,
) -> None:
    if on_status is not None:
        on_status(message, done, total)


_ITEM_HREF_RE = re.compile(r"items\.php\?id=(\d+)", re.IGNORECASE)
_ICON_RE = re.compile(r"itemimages/(\d+)\.(?:png|gif|jpg|webp)", re.IGNORECASE)
_FOCUS_RE = re.compile(
    r"Focus:\s*(?:<[^>]+>\s*)*([^<\n]+)",
    re.IGNORECASE,
)
_EFFECT_RE = re.compile(
    r"Effect:\s*(?:<[^>]+>\s*)*([^<\n]+)",
    re.IGNORECASE,
)
_TIER_HEAD_RE = re.compile(
    r'<a\s+name="tier(\d+)"></a>.*?<font[^>]*>\s*Tier\s+\d+\s+-\s*([^<]+)',
    re.IGNORECASE | re.DOTALL,
)
_RAIDARMOR_STUB_NAME_RE = re.compile(r"^[A-Z]{3} \w+$")
# Catalog-only: do not recommend crates, linings, emblems, or vendor junk.
# Equipped items still hydrate (Power Source names include "Riven Arcana").
_SKIP_NAME_RE = re.compile(
    r"diminished|riven arcana|emblem of|crate of|armor lining|fractured armor",
    re.IGNORECASE,
)
# EQ Resource groupgear placeholder rows (e.g. "all charm", "all finger //GGMM AC").
_PLACEHOLDER_NAME_RE = re.compile(r"(?i)^\s*all\s+|//")
_HEADER_TO_STAT = {
    "ac": "ac",
    "hp": "hp",
    "mana": "mana",
    "end": "endurance",
    "hstr": "hstr",
    "hsta": "hsta",
    "hint": "hint",
    "hwis": "hwis",
    "hagi": "hagi",
    "hdex": "hdex",
    "hcha": "hcha",
    "spell dmg": "spell_damage",
    "spell damage": "spell_damage",
}


def cache_path(expansion: str | None = None, *, gear_mode: str | None = None) -> Path:
    from inventory_parser.gear_mode import uses_group_catalog
    from inventory_parser.target_expansion import normalize_target_expansion, raid_bis_config

    cfg = raid_bis_config(normalize_target_expansion(expansion or _DEFAULT_EXPANSION))
    slug = (cfg or {}).get("slug") or "sor"
    if uses_group_catalog(gear_mode):
        if slug == "sor":
            return appdata_dir() / GROUP_CACHE_FILENAME
        return appdata_dir() / f"group_bis_catalog_{slug}.json"
    if slug == "sor":
        return appdata_dir() / CACHE_FILENAME
    return appdata_dir() / f"raid_bis_catalog_{slug}.json"


def raid_urls_for_expansion(expansion: str | None = None) -> dict[str, str]:
    from inventory_parser.target_expansion import normalize_target_expansion, raid_bis_config

    cfg = raid_bis_config(normalize_target_expansion(expansion or _DEFAULT_EXPANSION))
    if cfg is None:
        cfg = raid_bis_config(_DEFAULT_EXPANSION) or {}
    # Prefer explicit empty raidvendor over SoR fallback when the expansion
    # has no vendor page (e.g. House of Thule).
    if "raidvendor" in cfg:
        vendor = cfg.get("raidvendor") or ""
    else:
        vendor = RAIDVENDOR_URL if cfg.get("slug", "sor") == "sor" else ""
    return {
        "raidarmor": cfg.get("raidarmor", RAIDARMOR_URL),
        "raidgear": cfg.get("raidgear", RAIDGEAR_URL),
        "raidvendor": vendor,
        "raidloot_source": cfg.get("raidloot_source", _DEFAULT_EXPANSION),
        "host": cfg.get("host", "sor.eqresource.com"),
        "currency_fallback": cfg.get("currency_fallback", ""),
        "slug": cfg.get("slug", "sor"),
        "spell_expac": cfg.get("spell_expac", cfg.get("slug", "sor")),
        "evolver": cfg.get("evolver", ""),
    }


def item_cache_path() -> Path:
    return appdata_dir() / ITEM_CACHE_FILENAME


def _http_get(url: str, timeout: float = 45.0) -> str:
    return http_get_text(url, timeout=timeout, user_agent=USER_AGENT)


def _migrate_item_cache_v9_to_v10(entries: dict) -> dict:
    """Convert legacy inspect ``{labels, values}`` blocks to lean pair-lists."""
    from inventory_parser.item_inspect import lean_stat_blocks_for_storage

    migrated: dict = {}
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            migrated[key] = entry
            continue
        inspect = entry.get("inspect")
        if not isinstance(inspect, dict):
            migrated[key] = entry
            continue
        next_entry = dict(entry)
        next_inspect = dict(inspect)
        next_inspect["statBlocks"] = lean_stat_blocks_for_storage(
            inspect.get("statBlocks")
        )
        next_entry["inspect"] = next_inspect
        migrated[key] = next_entry
    return migrated


def _load_item_cache() -> dict:
    data = _load_json(item_cache_path())
    version = int(data.get("_version") or 0)
    entries = {k: v for k, v in data.items() if k != "_version"}
    if version == ITEM_CACHE_VERSION:
        return entries
    if version == _ITEM_CACHE_MIGRATE_FROM_VERSION:
        migrated = _migrate_item_cache_v9_to_v10(entries)
        try:
            _save_item_cache(migrated)
        except OSError:
            pass
        return migrated
    return {}


def _save_item_cache(cache: dict) -> None:
    payload = dict(cache)
    payload["_version"] = ITEM_CACHE_VERSION
    path = item_cache_path()
    path.write_text(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )


def _load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def should_skip_name(name: str) -> bool:
    """True when a catalog row should not be recommended as Raid/Group BiS.

    Not used when hydrating an item the character is already wearing.
    """
    text = name or ""
    return bool(_SKIP_NAME_RE.search(text) or _PLACEHOLDER_NAME_RE.search(text))


def _is_raidarmor_stub_name(name: str) -> bool:
    return bool(_RAIDARMOR_STUB_NAME_RE.fullmatch((name or "").strip()))


def _item_needs_page_hydrate(item: RaidGearCandidate) -> bool:
    """True when the catalog row is missing class, stats, icon, or a real name."""
    if item.classes is None:
        return True
    if _is_raidarmor_stub_name(item.name) or (item.name or "").startswith("Item "):
        return True
    if not item.icon_id:
        return True
    if not item.stats:
        return True
    return False


def parse_raidarmor_html(html: str) -> list[RaidGearCandidate]:
    """Parse class × slot matrices on sor.eqresource.com/raidarmor.php."""
    if not html:
        return []
    # Older hosts: <a name="tier1"></a>. Newer hosts (FoF): <a id="tier1"></a>.
    parts = re.split(r'<a\s+(?:name|id)="tier(\d+)"></a>', html, flags=re.IGNORECASE)
    items: list[RaidGearCandidate] = []
    seen: set[int] = set()
    # split keeps delimiters: [pre, '1', block1, '2', block2, ...]
    i = 1
    while i + 1 < len(parts):
        tier_n = parts[i].strip()
        block = parts[i + 1]
        i += 2
        tier = f"T{tier_n}" if tier_n.isdigit() else ""
        items.extend(_parse_raidarmor_block(block, tier, seen))
    if not items:
        items.extend(_parse_raidarmor_block(html, "T1", seen))
    return items


def _parse_raidarmor_block(
    html: str, tier: str, seen: set[int]
) -> list[RaidGearCandidate]:
    out: list[RaidGearCandidate] = []
    header_slots: list[str] = []
    for row_m in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", html, re.IGNORECASE | re.DOTALL):
        row = row_m.group(1)
        # Newer layout: every cell link has aria-label="WAR Wrist".
        labeled = _parse_labeled_armor_row(row, tier, seen)
        if labeled is not None:
            out.extend(labeled)
            continue
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.IGNORECASE | re.DOTALL)
        if not cells:
            continue
        texts = [_cell_text(c) for c in cells]
        if texts and texts[0].casefold() == "class":
            header_slots = []
            for label in texts[1:]:
                mapped = ARMOR_SLOT_HEADERS.get(label.strip().casefold())
                header_slots.append(mapped or "")
            continue
        if not header_slots or len(cells) < 2:
            continue
        class_abbr = ""
        for cell in cells[1:]:
            m = re.search(r">\s*([A-Z]{3})\s*<", cell)
            if m:
                class_abbr = m.group(1).upper()
                break
        if not class_abbr:
            continue
        for idx, cell in enumerate(cells[1:]):
            if idx >= len(header_slots) or not header_slots[idx]:
                continue
            href_m = _ITEM_HREF_RE.search(cell)
            if not href_m:
                continue
            item_id = int(href_m.group(1))
            if item_id in seen:
                continue
            seen.add(item_id)
            slot = header_slots[idx]
            out.append(
                RaidGearCandidate(
                    item_id=item_id,
                    name=f"{class_abbr} {slot}",
                    classes=frozenset({class_abbr}),
                    slots=frozenset({slot}),
                    tier=tier,
                    source="EQ Resource raidarmor",
                )
            )
    return out


_ARIA_LABEL_RE = re.compile(r'aria-label="([A-Za-z]{3})\s+([A-Za-z]+)"')


def _parse_labeled_armor_row(
    row: str, tier: str, seen: set[int]
) -> list[RaidGearCandidate] | None:
    """Parse a raidarmor row whose item links carry ``aria-label="WAR Wrist"``.

    Returns None when the row has no such links (old layout / header rows).
    """
    found = False
    out: list[RaidGearCandidate] = []
    for tag in re.findall(r"<a\b[^>]*>", row, re.IGNORECASE):
        label_m = _ARIA_LABEL_RE.search(tag)
        href_m = _ITEM_HREF_RE.search(tag)
        if not label_m or not href_m:
            continue
        slot = ARMOR_SLOT_HEADERS.get(label_m.group(2).casefold())
        if not slot:
            continue
        found = True
        item_id = int(href_m.group(1))
        if item_id in seen:
            continue
        seen.add(item_id)
        class_abbr = label_m.group(1).upper()
        out.append(
            RaidGearCandidate(
                item_id=item_id,
                name=f"{class_abbr} {slot}",
                classes=frozenset({class_abbr}),
                slots=frozenset({slot}),
                tier=tier,
                source="EQ Resource raidarmor",
            )
        )
    return out if found else None


def _cell_text(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


class _GearTableParser(HTMLParser):
    """Parse raidgear.php result tables: icon, name/id, numeric stats."""

    def __init__(self) -> None:
        super().__init__()
        self._in_td = False
        self._td_parts: list[str] = []
        self._td_href = ""
        self._td_icon = ""
        self._row: list[tuple[str, str, str]] = []
        self.header: list[str] = []
        self.rows: list[tuple[int, str, str | None, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = dict(attrs)
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._in_td = True
            self._td_parts = []
            self._td_href = ""
            self._td_icon = ""
        elif tag == "a" and self._in_td:
            href = ad.get("href") or ""
            if href:
                self._td_href = href
        elif tag == "img" and self._in_td:
            src = ad.get("src") or ""
            m = _ICON_RE.search(src)
            if m:
                self._td_icon = m.group(1)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._in_td:
            self._in_td = False
            text = re.sub(r"\s+", " ", " ".join(self._td_parts)).strip()
            self._row.append((self._td_href, text, self._td_icon))
        elif tag == "tr":
            self._finish_row()

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._td_parts.append(data)

    def _finish_row(self) -> None:
        cells = self._row
        self._row = []
        if not cells:
            return
        texts = [t for _h, t, _i in cells]
        joined = " ".join(texts).casefold()
        lowered = {t.strip().casefold() for t in texts}
        if "item name" in joined and "ac" in joined:
            self.header = [t.strip() for t in texts]
            return
        # Newer layout (FoF): <th>Item</th><th>AC</th>...
        if "item" in lowered and "ac" in lowered:
            self.header = [t.strip() for t in texts]
            return
        item_id = 0
        name = ""
        icon = None
        for href, text, icon_id in cells:
            m = _ITEM_HREF_RE.search(href) or _ITEM_HREF_RE.search(text)
            if m:
                item_id = int(m.group(1))
                name = text.strip() or name
            if icon_id and not icon:
                icon = icon_id
        if item_id <= 0:
            return
        self.rows.append((item_id, name, icon, texts))


def parse_raidgear_html(
    html: str, *, default_slot: str = "", default_tier: str = ""
) -> list[RaidGearCandidate]:
    """Parse jewelry/other-slot tables from raidgear.php."""
    if not html:
        return []
    slot = default_slot or _slot_from_caption(html)
    tier = default_tier or _tier_from_caption(html)
    parser = _GearTableParser()
    try:
        parser.feed(html)
    except Exception:
        return []
    header_keys: list[str | None] = []
    for label in parser.header:
        header_keys.append(_HEADER_TO_STAT.get(label.strip().casefold()))

    out: list[RaidGearCandidate] = []
    seen: set[int] = set()
    for item_id, name, icon, texts in parser.rows:
        if item_id in seen or should_skip_name(name):
            continue
        seen.add(item_id)
        stats: dict[str, int] = {}
        if header_keys and len(texts) == len(header_keys):
            for key, raw in zip(header_keys, texts):
                if not key:
                    continue
                n = _cell_int(raw)
                if n is not None:
                    stats[key] = n
        slots = frozenset({slot}) if slot else frozenset()
        out.append(
            RaidGearCandidate(
                item_id=item_id,
                name=name or f"Item {item_id}",
                stats=clean_stats(stats),
                classes=None,
                slots=slots,
                tier=tier,
                icon_id=icon,
                source="EQ Resource raidgear",
            )
        )
    return out


def _lore_group_from_url(url: str) -> str:
    """``loregroup=`` query value, with ``+`` and ``%27`` decoded."""
    if not url:
        return ""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    raw = (query.get("loregroup") or [""])[0]
    return urllib.parse.unquote_plus(raw).strip()


def parse_evolver_search_html(
    html: str,
    *,
    url: str = "",
    slot: str = "Back",
) -> list[RaidGearCandidate]:
    """Parse an evolver lore-group search into Back (or other) catalog rows.

    EQ Resource lists these on ``itemsearch.php?loregroup=`` rather than
    ``raidgear.php``. The search table has stats and icons; class comes from
    item-page hydrate.
    """
    lore = _lore_group_from_url(url)
    parsed = parse_raidgear_html(html, default_slot=slot, default_tier="")
    stamped: list[RaidGearCandidate] = []
    for item in parsed:
        stamped.append(
            RaidGearCandidate(
                item_id=item.item_id,
                name=item.name,
                stats=item.stats,
                classes=item.classes,
                slots=item.slots or (frozenset({slot}) if slot else frozenset()),
                tier=item.tier,
                lore_group=item.lore_group or lore or None,
                icon_id=item.icon_id,
                focus=item.focus,
                effect=item.effect,
                source="EQ Resource evolver",
            )
        )
    return stamped


def _slot_from_caption(html: str) -> str:
    m = re.search(
        r"Search results for\s*<b><font[^>]*>([^<]+)</font></b>",
        html,
        re.IGNORECASE,
    )
    if not m:
        return ""
    label = m.group(1).strip().casefold()
    mapping = {
        "back": "Back",
        "charm": "Charm",
        "ear": "Ear",
        "face": "Face",
        "finger": "Fingers",
        "fingers": "Fingers",
        "neck": "Neck",
        "range": "Range",
        "shoulder": "Shoulders",
        "shoulders": "Shoulders",
        "waist": "Waist",
    }
    return mapping.get(label, "")


def _tier_from_caption(html: str) -> str:
    m = re.search(r"Raid Tier\s+(\d+)", html, re.IGNORECASE)
    if m:
        return f"T{m.group(1)}"
    if re.search(r"Raid Tier</font></b>\s*All", html, re.IGNORECASE):
        return ""
    return ""


def _cell_int(raw: str) -> int | None:
    text = (raw or "").strip()
    if not text or not re.fullmatch(r"-?\d+", text):
        return None
    return int(text)


def _labeled_spell_names(html: str, pattern: re.Pattern[str]) -> str:
    """Collect every Effect:/Focus: name on the page (items often have click + worn)."""
    names: list[str] = []
    seen: set[str] = set()
    for match in pattern.finditer(html or ""):
        raw = re.sub(r"\s+", " ", match.group(1)).strip()
        # Drop trailing UI suffixes like "- Casting Time: 0.5s" / "- Worn" for cleaner storage,
        # but keep the spell name itself for matching.
        name = re.split(r"\s*-\s*(?:Casting Time|Worn)\b", raw, maxsplit=1, flags=re.I)[0]
        name = name.strip(" -")
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        names.append(name)
    return "; ".join(names)


def parse_item_page(html: str, item_id: int, *, name_hint: str = "") -> RaidGearCandidate | None:
    """Hydrate stats, class, slot, focus, effect, and icon from an EQ Resource item page."""
    if not html or item_id <= 0:
        return None
    name_m = _NAME_RE.search(html)
    name = (name_m.group(1).strip() if name_m else "") or (name_hint or f"Item {item_id}")
    stats = _stats_from_eqr_html(html)
    classes = parse_eqresource_item_class_set(html)
    slot_m = _SLOT_RE.search(html)
    slot_text = slot_m.group(1).strip() if slot_m else ""
    slots = _allowed_from_eqr_slot_text(re.sub(r"\s+", " ", slot_text))
    focus = _labeled_spell_names(html, _FOCUS_RE)
    effect = _labeled_spell_names(html, _EFFECT_RE)
    icon_m = _ICON_RE.search(html)
    tier = ""
    tier_m = re.search(r"Raid\s*[-–]\s*Tier\s*(\d+)", html, re.IGNORECASE)
    if tier_m:
        tier = f"T{tier_m.group(1)}"
    return RaidGearCandidate(
        item_id=item_id,
        name=name,
        stats=clean_stats(stats),
        classes=classes,
        slots=slots,
        tier=tier,
        lore_group=parse_eqresource_lore_group(html),
        icon_id=icon_m.group(1) if icon_m else None,
        focus=focus,
        effect=effect,
        source="EQ Resource",
    )


def _better_name(base: RaidGearCandidate, extra: RaidGearCandidate) -> str:
    extra_name = (extra.name or "").strip()
    base_name = (base.name or "").strip()
    if _is_raidarmor_stub_name(base_name) and extra_name and extra_name != base_name:
        return extra_name
    return extra_name or base_name


def _prefer_source(base: str, extra: str) -> str:
    """Keep catalog origin tags; do not let generic item-page source wipe them."""
    base_s = (base or "").strip()
    extra_s = (extra or "").strip()
    if not base_s:
        return extra_s
    if not extra_s:
        return base_s
    # Item-page hydrate uses plain "EQ Resource"; keep raidarmor/raidgear tags.
    if extra_s.casefold() == "eq resource" and base_s.casefold() != "eq resource":
        return base_s
    return extra_s or base_s


def merge_hydrated(base: RaidGearCandidate, extra: RaidGearCandidate) -> RaidGearCandidate:
    # Prefer the longer effect/focus string (hydrated pages list click + worn).
    focus = extra.focus if len(extra.focus or "") >= len(base.focus or "") else base.focus
    effect = extra.effect if len(extra.effect or "") >= len(base.effect or "") else base.effect
    return RaidGearCandidate(
        item_id=base.item_id,
        name=_better_name(base, extra),
        stats=merge_stats(base.stats, extra.stats),
        classes=extra.classes if extra.classes is not None else base.classes,
        slots=extra.slots or base.slots,
        tier=extra.tier or base.tier,
        lore_group=extra.lore_group or base.lore_group,
        icon_id=extra.icon_id or base.icon_id,
        focus=focus or "",
        effect=effect or "",
        source=_prefer_source(base.source, extra.source),
        prestige=bool(base.prestige or extra.prestige),
    )


def raidgear_url(
    slot_type: str,
    *,
    tier: str = "4",
    expansion: str | None = None,
    stat: str = "ac",
) -> str:
    base = raid_urls_for_expansion(expansion)["raidgear"]
    params: dict[str, str] = {
        "class": "",
        "type": slot_type,
        "stat": stat,
        "Submit": "Submit",
    }
    if tier:
        params["tier"] = tier
    q = urllib.parse.urlencode(params)
    return f"{base}?{q}"


def _merge_raidgear_candidates(
    rows: list[RaidGearCandidate],
) -> list[RaidGearCandidate]:
    """Dedupe by item_id, preferring richer name/stats/tier/icon."""
    by_id: dict[int, RaidGearCandidate] = {}
    for item in rows:
        if item.item_id <= 0:
            continue
        prior = by_id.get(item.item_id)
        if prior is None:
            by_id[item.item_id] = item
            continue
        by_id[item.item_id] = merge_hydrated(prior, item)
    return list(by_id.values())


def fetch_raidgear_slot(
    slot_type: str,
    slot_name: str,
    *,
    expansion: str | None = None,
    html_overrides: dict[str, str] | None = None,
    allow_network: bool = True,
    tiers: tuple[str, ...] = RAIDGEAR_TIER_QUERIES,
    stat: str = "ac",
) -> tuple[list[str], list[RaidGearCandidate]]:
    """Fetch one raidgear type across multiple tier queries and merge."""
    html_overrides = html_overrides or {}
    urls: list[str] = []
    collected: list[RaidGearCandidate] = []
    for tier in tiers:
        key = f"raidgear:{slot_type}:t{tier or 'all'}"
        legacy_key = f"raidgear:{slot_type}"
        url = raidgear_url(slot_type, tier=tier, expansion=expansion, stat=stat)
        gear_html = html_overrides.get(key)
        if gear_html is None and tier == "4":
            gear_html = html_overrides.get(legacy_key)
        if gear_html is None:
            if not allow_network:
                continue
            gear_html = _http_get(url)
        urls.append(url)
        collected.extend(
            parse_raidgear_html(gear_html, default_slot=slot_name, default_tier="")
        )
    return urls, _merge_raidgear_candidates(collected)


def _classes_to_stored(classes: frozenset[str] | None) -> list[str] | None:
    if classes is None:
        return None
    if not classes:
        return sorted(ALL_CLASS_ABBRS)
    return sorted(classes)


def _classes_from_stored(raw: object) -> frozenset[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        return None
    tokens = [str(c).strip().upper() for c in raw if str(c).strip()]
    if not tokens:
        # Legacy cache: [] was both unhydrated jewelry and Class: All.
        # Treat as unknown so restricted items are never assumed wearable.
        return None
    if tokens == [_CLASS_ALL_TOKEN] or set(tokens) >= ALL_CLASS_ABBRS:
        return frozenset()
    return frozenset(t for t in tokens if t != _CLASS_ALL_TOKEN and t in ALL_CLASS_ABBRS)


def _candidate_to_dict(item: RaidGearCandidate) -> dict:
    stored = _classes_to_stored(item.classes)
    return {
        "item_id": item.item_id,
        "name": item.name,
        "stats": dict(item.stats),
        "classes": stored,
        "class_all": bool(item.classes is not None and not item.classes),
        "slots": sorted(item.slots),
        "tier": item.tier,
        "lore_group": item.lore_group,
        "icon_id": item.icon_id,
        "focus": item.focus,
        "effect": item.effect,
        "source": item.source,
        "prestige": bool(item.prestige),
    }


def _candidate_from_dict(raw: dict) -> RaidGearCandidate:
    if raw.get("class_all"):
        classes: frozenset[str] | None = frozenset()
    else:
        classes = _classes_from_stored(raw.get("classes"))
    return RaidGearCandidate(
        item_id=int(raw["item_id"]),
        name=str(raw.get("name") or f"Item {raw['item_id']}"),
        stats=clean_stats(raw.get("stats") or {}),
        classes=classes,
        slots=frozenset(str(s) for s in (raw.get("slots") or [])),
        tier=str(raw.get("tier") or ""),
        lore_group=raw.get("lore_group"),
        icon_id=raw.get("icon_id"),
        focus=str(raw.get("focus") or ""),
        effect=str(raw.get("effect") or ""),
        source=str(raw.get("source") or "EQ Resource"),
        prestige=bool(raw.get("prestige")),
    )


def _entry_has_inspect(entry: dict | None) -> bool:
    if not isinstance(entry, dict):
        return False
    raw = entry.get("inspect")
    return isinstance(raw, dict) and bool(str(raw.get("name") or "").strip())


def _item_cache_entry(
    item: RaidGearCandidate,
    *,
    inspect: object | None = None,
    inspect_raw: dict | None = None,
    fetched_at: str | None = None,
) -> dict:
    payload = _candidate_to_dict(item)
    entry = {
        "ok": True,
        "fetched_at": fetched_at or datetime.now(timezone.utc).isoformat(),
        "classes": payload["classes"],
        "class_all": payload["class_all"],
        "item": payload,
    }
    if inspect is not None:
        from inventory_parser.item_inspect import inspect_to_storage_dict

        stored = inspect_to_storage_dict(inspect)
        stored["itemId"] = item.item_id
        entry["inspect"] = stored
    elif isinstance(inspect_raw, dict) and inspect_raw.get("name"):
        from inventory_parser.item_inspect import lean_stat_blocks_for_storage

        stored = dict(inspect_raw)
        stored["statBlocks"] = lean_stat_blocks_for_storage(stored.get("statBlocks"))
        entry["inspect"] = stored
    return entry


def _cached_item_from_entry(entry: dict) -> RaidGearCandidate | None:
    raw = entry.get("item")
    if not isinstance(raw, dict) or not raw.get("item_id"):
        return None
    if raw.get("classes") is None and entry.get("classes") is not None:
        raw = {
            **raw,
            "classes": entry.get("classes"),
            "class_all": entry.get("class_all"),
        }
    return _candidate_from_dict(raw)


def _item_cache_classes_stale(entry: dict | None, item: RaidGearCandidate) -> bool:
    if not entry or not entry.get("ok"):
        return True
    cached = _cached_item_from_entry(entry)
    if cached is None:
        return True
    return cached.classes != item.classes


def _fetch_group_catalog(
    *,
    gear_mode: str,
    allow_network: bool = True,
    item_html_by_id: dict[int, str] | None = None,
    polite_delay_s: float = 0.05,
    hydrate: bool = True,
    on_status: StatusFn | None = None,
    expansion: str | None = None,
) -> RaidBisCatalog:
    """Load Group/F2P BiS from AppData group_bis_catalog (seeded from EQGM-Web)."""
    from inventory_parser.gear_mode import bis_section_title, filters_non_prestige

    now = datetime.now(timezone.utc).isoformat()
    title = bis_section_title(gear_mode)
    path = cache_path(expansion, gear_mode=gear_mode)
    cache = _load_json(path)
    cached = cache.get("catalog") if isinstance(cache.get("catalog"), dict) else None
    cached_items = cached.get("items") if isinstance(cached, dict) else None
    if not isinstance(cached_items, list) or not cached_items:
        warning = (
            f"{title} catalog not found ({path.name})."
        )
        _emit_status(on_status, warning)
        return RaidBisCatalog(
            items=[],
            fetched_at=now,
            from_cache=False,
            warning=warning,
            urls=[],
            vendor=None,
        )

    items = [_candidate_from_dict(d) for d in cached_items if isinstance(d, dict)]
    if filters_non_prestige(gear_mode):
        items = [item for item in items if not item.prestige]
    urls = list(cached.get("urls") or [])
    _emit_status(on_status, f"Using cached {title} catalog…")

    by_id: dict[int, RaidGearCandidate] = {}
    for item in items:
        by_id.setdefault(item.item_id, item)

    if hydrate:
        hydrate_network = bool(allow_network)
        hydrated = _hydrate_items(
            list(by_id.values()),
            item_html_by_id=item_html_by_id or {},
            allow_network=hydrate_network,
            skip_hydrated=True,
            polite_delay_s=polite_delay_s,
            on_status=on_status,
        )
        for item_id, extra in hydrated.items():
            base = by_id.get(item_id)
            if base is None:
                by_id[item_id] = extra
            else:
                by_id[item_id] = merge_hydrated(base, extra)

    ready = [i for i in by_id.values() if i.item_id > 0 and not should_skip_name(i.name)]
    if filters_non_prestige(gear_mode):
        ready = [item for item in ready if not item.prestige]
    return RaidBisCatalog(
        items=ready,
        fetched_at=str(cached.get("fetched_at") or now),
        from_cache=True,
        warning=None,
        urls=urls,
        vendor=None,
    )


def fetch_catalog(
    *,
    force_refresh: bool = False,
    allow_network: bool = True,
    html_overrides: dict[str, str] | None = None,
    item_html_by_id: dict[int, str] | None = None,
    polite_delay_s: float = 0.05,
    hydrate: bool = True,
    on_status: StatusFn | None = None,
    expansion: str | None = None,
    gear_mode: str | None = None,
) -> RaidBisCatalog:
    """Build the raid/group armor + jewelry catalog for the target expansion."""
    from inventory_parser.gear_mode import normalize_gear_mode, uses_group_catalog

    mode = normalize_gear_mode(gear_mode)
    if uses_group_catalog(mode):
        return _fetch_group_catalog(
            gear_mode=mode,
            allow_network=allow_network,
            item_html_by_id=item_html_by_id,
            polite_delay_s=polite_delay_s,
            hydrate=hydrate,
            on_status=on_status,
            expansion=expansion,
        )

    now = datetime.now(timezone.utc).isoformat()
    html_overrides = html_overrides or {}
    item_html_by_id = item_html_by_id or {}
    urls_cfg = raid_urls_for_expansion(expansion)
    armor_url = urls_cfg["raidarmor"]
    vendor_url = urls_cfg.get("raidvendor") or ""
    cache = _load_json(cache_path(expansion))
    warning: str | None = None
    urls: list[str] = [armor_url]
    if vendor_url:
        urls.append(vendor_url)
    items: list[RaidGearCandidate] = []
    from_cache = False
    vendor: RaidVendorCatalog | None = None
    # True when disk had a currency-only vendor object (blocks Missing Ores until refetched).
    empty_vendor_stub = False
    use_overrides = bool(html_overrides)
    cached = cache.get("catalog") if not force_refresh else None
    cached_items = cached.get("items") if isinstance(cached, dict) else None

    if (
        not use_overrides
        and isinstance(cached_items, list)
        and len(cached_items) > 0
    ):
        items = [_candidate_from_dict(d) for d in cached_items]
        from_cache = True
        urls = list(cached.get("urls") or urls)
        vendor = vendor_catalog_from_dict(cache.get("vendor"))
        # Empty stub (currency only, no items) must not block a live vendor fetch.
        if vendor is not None and not vendor.items:
            vendor = None
            empty_vendor_stub = True
        _emit_status(on_status, "Using cached Raid BiS catalog…")
    else:
        try:
            _emit_status(on_status, "Fetching from EQ Resource…")
            armor_html = html_overrides.get("raidarmor")
            if armor_html is None:
                if not allow_network:
                    raise RuntimeError("network disabled")
                armor_html = _http_get(armor_url)
            items.extend(parse_raidarmor_html(armor_html))

            gear_jobs: list[tuple[str, str, str, str]] = [
                *((t, n, "ac", "EQ Resource raidgear") for t, n in JEWELRY_TYPE_SLOTS),
                *(
                    (t, n, "damage", "EQ Resource raidgear weapon")
                    for t, n in WEAPON_TYPE_SLOTS
                ),
            ]

            def _gear_job(
                slot_type: str, slot_name: str, stat: str, source: str
            ) -> tuple[list[str], list[RaidGearCandidate]]:
                job_urls, parsed = fetch_raidgear_slot(
                    slot_type,
                    slot_name,
                    expansion=expansion,
                    html_overrides=html_overrides,
                    allow_network=allow_network,
                    stat=stat,
                )
                tagged = [
                    RaidGearCandidate(
                        item_id=p.item_id,
                        name=p.name,
                        stats=p.stats,
                        classes=p.classes,
                        slots=p.slots,
                        tier=p.tier,
                        lore_group=p.lore_group,
                        icon_id=p.icon_id,
                        focus=p.focus,
                        effect=p.effect,
                        source=source,
                    )
                    for p in parsed
                ]
                return job_urls, tagged

            if use_overrides or _CATALOG_FETCH_WORKERS <= 1:
                for slot_type, slot_name, stat, source in gear_jobs:
                    job_urls, parsed = _gear_job(slot_type, slot_name, stat, source)
                    urls.extend(job_urls)
                    items.extend(parsed)
            else:
                with ThreadPoolExecutor(max_workers=_CATALOG_FETCH_WORKERS) as pool:
                    futures = [
                        pool.submit(_gear_job, slot_type, slot_name, stat, source)
                        for slot_type, slot_name, stat, source in gear_jobs
                    ]
                    for fut in as_completed(futures):
                        job_urls, parsed = fut.result()
                        urls.extend(job_urls)
                        items.extend(parsed)
            evolver_url = (urls_cfg.get("evolver") or "").strip()
            if evolver_url:
                urls.append(evolver_url)
                evolver_html = html_overrides.get("evolver")
                if evolver_html is None and allow_network and not use_overrides:
                    try:
                        evolver_html = _http_get(evolver_url)
                    except (urllib.error.URLError, TimeoutError, OSError) as exc:
                        warning = f"Evolver search failed ({exc})."
                        evolver_html = None
                if evolver_html:
                    evolver_items = parse_evolver_search_html(
                        evolver_html, url=evolver_url
                    )
                    if evolver_items:
                        items.extend(evolver_items)
                    else:
                        warning = "Evolver search returned no items."
            if not items:
                raise ValueError("EQ Resource raid catalog returned no items")
            vendor = _load_vendor(
                html_overrides=html_overrides,
                allow_network=allow_network,
                polite_delay_s=polite_delay_s,
                cache=cache,
                now=now,
                force_refresh=force_refresh,
                expansion=expansion,
            )
            if html_overrides or allow_network:
                cache["catalog"] = {
                    "fetched_at": now,
                    "urls": urls,
                    "items": [_candidate_to_dict(i) for i in items],
                    "expansion": urls_cfg.get("slug", "sor"),
                }
                if vendor is not None:
                    cache["vendor"] = vendor_catalog_to_dict(vendor)
                    cache["vendor"]["fetched_at"] = now
                if not html_overrides:
                    _save_json(cache_path(expansion), cache)
        except (
            urllib.error.URLError,
            TimeoutError,
            ValueError,
            OSError,
            RuntimeError,
        ) as exc:
            cached = cache.get("catalog") if not force_refresh else None
            if cached and cached.get("items"):
                items = [_candidate_from_dict(d) for d in cached["items"]]
                from_cache = True
                warning = (
                    f"Live EQ Resource raid catalog failed ({exc}); using cache."
                )
                vendor = vendor_catalog_from_dict(cache.get("vendor"))
                if vendor is not None and not vendor.items:
                    vendor = None
                    empty_vendor_stub = True
                _emit_status(on_status, "Using cached Raid BiS catalog…")
            else:
                # EQ Resource is the only Raid BiS source: report the failure.
                return RaidBisCatalog(
                    items=[],
                    fetched_at=now,
                    from_cache=False,
                    warning=f"Raid BiS catalog failed ({exc}).",
                    urls=urls,
                    vendor=_load_vendor(
                        html_overrides=html_overrides,
                        allow_network=False,
                        polite_delay_s=0,
                        cache=cache,
                        now=now,
                        force_refresh=force_refresh,
                        expansion=expansion,
                    ),
                )

    by_id: dict[int, RaidGearCandidate] = {}
    for item in items:
        by_id.setdefault(item.item_id, item)

    if hydrate:
        hydrate_network = bool(allow_network) and not html_overrides
        hydrated = _hydrate_items(
            list(by_id.values()),
            item_html_by_id=item_html_by_id,
            allow_network=hydrate_network,
            skip_hydrated=from_cache,
            polite_delay_s=polite_delay_s,
            on_status=on_status,
        )
        for item_id, extra in hydrated.items():
            base = by_id.get(item_id)
            if base is None:
                by_id[item_id] = extra
            else:
                by_id[item_id] = merge_hydrated(base, extra)
        if not html_overrides and (allow_network or from_cache):
            cache["catalog"] = {
                "fetched_at": cache.get("catalog", {}).get("fetched_at") or now,
                "urls": urls,
                "items": [_candidate_to_dict(i) for i in by_id.values()],
            }
            if vendor is not None:
                cache["vendor"] = vendor_catalog_to_dict(vendor)
                cache["vendor"]["fetched_at"] = now
            _save_json(cache_path(expansion), cache)
            if allow_network:
                _backfill_item_cache_classes(list(by_id.values()))

    ready = [i for i in by_id.values() if i.item_id > 0 and not should_skip_name(i.name)]
    if vendor is None or not vendor.items:
        # Warm gear catalog: stay offline unless the disk vendor was an empty stub.
        allow_vendor_network = allow_network and not html_overrides and (
            empty_vendor_stub or not from_cache
        )
        vendor = _load_vendor(
            html_overrides=html_overrides,
            allow_network=allow_vendor_network,
            polite_delay_s=polite_delay_s,
            cache=cache,
            now=now,
            force_refresh=force_refresh,
            expansion=expansion,
        )
    return RaidBisCatalog(
        items=ready,
        fetched_at=now,
        from_cache=from_cache,
        warning=warning,
        urls=urls,
        vendor=vendor,
    )


def _load_vendor(
    *,
    html_overrides: dict[str, str],
    allow_network: bool,
    polite_delay_s: float,
    cache: dict,
    now: str,
    force_refresh: bool,
    expansion: str | None = None,
) -> RaidVendorCatalog | None:
    vendor_url = (raid_urls_for_expansion(expansion).get("raidvendor") or "").strip()
    html = html_overrides.get("raidvendor")
    if html is None and allow_network and vendor_url:
        if polite_delay_s > 0:
            time.sleep(polite_delay_s)
        try:
            html = _http_get(vendor_url)
        except (urllib.error.URLError, TimeoutError, OSError):
            html = None
    if html:
        vendor = parse_raidvendor_html(html, url=vendor_url or "")
        vendor.fetched_at = now
        if vendor.items:
            return vendor
        # Currency-only parse (no purchasable rows) is not usable for Missing Ores.
    if html_overrides or force_refresh:
        return None
    cached_vendor = vendor_catalog_from_dict(cache.get("vendor"))
    if cached_vendor is not None and cached_vendor.items:
        return cached_vendor
    return None


def _backfill_item_cache_classes(items: list[RaidGearCandidate]) -> None:
    """Persist usable class lists onto per-item cache entries."""
    item_cache = _load_item_cache()
    dirty = False
    for item in items:
        if item.item_id <= 0 or item.classes is None:
            continue
        if _item_needs_page_hydrate(item):
            continue
        key = str(item.item_id)
        if not _item_cache_classes_stale(item_cache.get(key), item):
            continue
        prior = item_cache.get(key) if isinstance(item_cache.get(key), dict) else {}
        prior_inspect = prior.get("inspect") if isinstance(prior.get("inspect"), dict) else None
        item_cache[key] = _item_cache_entry(
            item,
            inspect_raw=prior_inspect,
            fetched_at=str(prior.get("fetched_at") or "") or None,
        )
        dirty = True
    if dirty:
        _save_item_cache(item_cache)


def _hydrate_items(
    items: list[RaidGearCandidate],
    *,
    item_html_by_id: dict[int, str],
    allow_network: bool,
    polite_delay_s: float,
    skip_hydrated: bool = False,
    on_status: StatusFn | None = None,
) -> dict[int, RaidGearCandidate]:
    item_cache = _load_item_cache()
    out: dict[int, RaidGearCandidate] = {}
    fetched = 0
    cache_dirty = False
    network_ids: list[int] = []
    for item in items:
        if item.item_id <= 0:
            continue
        if item.item_id in item_html_by_id:
            continue
        key = str(item.item_id)
        entry = item_cache.get(key)
        if isinstance(entry, dict) and entry.get("ok"):
            cached_item = _cached_item_from_entry(entry)
            if cached_item is not None and (
                not _item_needs_page_hydrate(cached_item) or not allow_network
            ):
                if _entry_has_inspect(entry) or not allow_network:
                    continue
        if not allow_network:
            continue
        if skip_hydrated and not _item_needs_page_hydrate(item):
            continue
        network_ids.append(item.item_id)
    network_total = len(network_ids)
    if on_status is not None:
        if network_total:
            _emit_status(
                on_status,
                "Fetching item details from EQ Resource…",
                0,
                network_total,
            )
        elif items:
            _emit_status(on_status, "Using cached item details…", 1, 1)

    live_html: dict[int, str | None] = {}
    if network_ids and allow_network:

        def _fetch_one(item_id: int) -> tuple[int, str | None]:
            try:
                return item_id, _http_get(EQRESOURCE_ITEM_URL.format(item_id=item_id))
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                return item_id, None

        workers = min(_CATALOG_FETCH_WORKERS, len(network_ids))
        if workers <= 1:
            for item_id in network_ids:
                if fetched > 0 and polite_delay_s > 0:
                    time.sleep(polite_delay_s)
                iid, page_html = _fetch_one(item_id)
                live_html[iid] = page_html
                fetched += 1
                _emit_status(
                    on_status,
                    f"Fetching item details from EQ Resource… ({fetched}/{network_total})",
                    fetched,
                    max(network_total, 1),
                )
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_fetch_one, iid): iid for iid in network_ids}
                for fut in as_completed(futures):
                    iid, page_html = fut.result()
                    live_html[iid] = page_html
                    fetched += 1
                    _emit_status(
                        on_status,
                        f"Fetching item details from EQ Resource… ({fetched}/{network_total})",
                        fetched,
                        max(network_total, 1),
                    )


    for item in items:
        key = str(item.item_id)
        html = item_html_by_id.get(item.item_id)
        if html is None and item.item_id in live_html:
            html = live_html[item.item_id]
        parsed: RaidGearCandidate | None = None
        inspect = None
        fetched_live = item.item_id in live_html
        if html is not None:
            from inventory_parser.item_inspect import parse_item_inspect

            parsed = parse_item_page(html, item.item_id, name_hint=item.name)
            inspect = parse_item_inspect(html, item.item_id, name_hint=item.name)
        if parsed is None and key in item_cache and item_cache[key].get("ok"):
            cached_item = _cached_item_from_entry(item_cache[key])
            if cached_item is not None and (
                not _item_needs_page_hydrate(cached_item) or not allow_network
            ):
                if _entry_has_inspect(item_cache[key]) or not allow_network:
                    parsed = cached_item
        if fetched_live:
            item_cache[key] = (
                _item_cache_entry(parsed, inspect=inspect)
                if parsed is not None
                else {
                    "ok": False,
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "classes": None,
                    "class_all": False,
                    "item": None,
                }
            )
            cache_dirty = True
        elif parsed is not None and inspect is not None:
            prior = item_cache.get(key) if isinstance(item_cache.get(key), dict) else {}
            item_cache[key] = _item_cache_entry(
                parsed,
                inspect=inspect,
                fetched_at=str(prior.get("fetched_at") or "") or None,
            )
            cache_dirty = True
        if parsed is not None:
            out[item.item_id] = parsed
            if parsed.classes is not None and _item_cache_classes_stale(
                item_cache.get(key), parsed
            ):
                prior = item_cache.get(key) if isinstance(item_cache.get(key), dict) else {}
                item_cache[key] = _item_cache_entry(
                    parsed,
                    inspect=inspect,
                    inspect_raw=prior.get("inspect") if inspect is None else None,
                )
                cache_dirty = True
    if cache_dirty and allow_network:
        _save_item_cache(item_cache)
    return out


def hydrate_item_ids(
    item_ids: list[int],
    *,
    item_html_by_id: dict[int, str] | None = None,
    allow_network: bool = True,
    polite_delay_s: float = 0.05,
    on_status: StatusFn | None = None,
) -> dict[int, RaidGearCandidate]:
    """Fetch/cache EQ Resource pages for equipped items not already in the catalog."""
    stubs = [RaidGearCandidate(item_id=i, name=f"Item {i}") for i in item_ids if i > 0]
    return _hydrate_items(
        stubs,
        item_html_by_id=item_html_by_id or {},
        allow_network=allow_network,
        polite_delay_s=polite_delay_s,
        on_status=on_status,
    )
