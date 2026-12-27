"""Parse EQ Resource spell search HTML for catalog scraping."""

from __future__ import annotations

import re
from html import unescape

from inventory_parser.eqresource_expansions import SPELL_EXPANSION_BY_IMAGE
from inventory_parser.missing_spells import strip_spell_rank

# High-level Missing Spells / Missing Runes band.
LEVEL_MIN = 121
LEVEL_MAX = 130

# All scrapable expansion icons (includes fof.jpg for Favors of Fortune).
EXPANSION_BY_IMAGE: dict[str, str] = dict(SPELL_EXPANSION_BY_IMAGE)

SPELL_LINK_RE = re.compile(
    r'<a\s+href=spells\.php\?id=(?P<id>\d+)[^>]*>(?P<name>[^<]+)</a>',
    re.I,
)
EXPANSION_IMG_RE = re.compile(r'<img\s+src="images/(?P<img>[^"]+)"', re.I)
RK_III_RE = re.compile(r"Rk\.?\s*III\b", re.I)

SPELL_SEARCH_BASE = "https://spells.eqresource.com/spellsearch.php"

CLASS_ABBRS: tuple[str, ...] = (
    "BRD",
    "BST",
    "BER",
    "CLR",
    "DRU",
    "ENC",
    "MAG",
    "MNK",
    "NEC",
    "PAL",
    "RNG",
    "ROG",
    "SHD",
    "SHM",
    "WAR",
    "WIZ",
)


def catalog_key(level: int, spell_name: str) -> str:
    return f"{level}|{strip_spell_rank(spell_name).casefold()}"


def spell_search_url(*, class_abbr: str, expac: str, level: int = 1) -> str:
    """Build a live spellsearch URL filtered to one expansion."""
    import urllib.parse

    q = urllib.parse.urlencode(
        {
            "name": "",
            "class": class_abbr.lower(),
            "level": str(level),
            "range": "greater",
            "expac": expac,
            "source": "live",
            "searchname": "true",
        }
    )
    return f"{SPELL_SEARCH_BASE}?{q}"


def parse_spell_search_html(
    html: str,
    *,
    level_min: int | None = LEVEL_MIN,
    level_max: int | None = LEVEL_MAX,
    expansion_hint: str | None = None,
) -> list[dict[str, object]]:
    """Regex-based parser (EQ Resource tables often omit closing </tr> tags).

    When ``level_min`` / ``level_max`` are None, all levels are accepted.
    ``expansion_hint`` is used when a row has no expansion icon but the page
    was fetched with ``expac=``.
    """
    spells: list[dict[str, object]] = []
    current_level: int | None = None

    for chunk in re.split(r"<h2>\s*<center>\s*Level\s+(\d+)", html, flags=re.I):
        if not chunk:
            continue
        level_match = re.match(r"(\d+)", chunk)
        if level_match:
            current_level = int(level_match.group(1))
        if current_level is None:
            continue
        if level_min is not None and current_level < level_min:
            continue
        if level_max is not None and current_level > level_max:
            continue

        for row in re.split(r"<tr\b", chunk, flags=re.I)[1:]:
            link = SPELL_LINK_RE.search(row)
            if not link:
                continue
            name = unescape(link.group("name")).strip()
            if not RK_III_RE.search(name):
                continue
            img_match = None
            for img in EXPANSION_IMG_RE.finditer(row):
                img_match = img
            expansion: str | None = None
            if img_match is not None:
                expansion = EXPANSION_BY_IMAGE.get(img_match.group("img"))
            if expansion is None:
                expansion = expansion_hint
            if expansion is None:
                continue
            spells.append(
                {
                    "level": current_level,
                    "name": name,
                    "spell_id": int(link.group("id")),
                    "expansion": expansion,
                }
            )
    return spells
