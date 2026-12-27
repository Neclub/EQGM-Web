"""EQ Resource expansion hosts for Raid BiS URL config.

Favors of Fortune (FoF) is live; its host serves raidarmor.php, raidgear.php,
and raidvendor.php. Its evolver cloaks are the Cloak of Fortune's Fool lore group.

Catalog scrapes and EQGM-Web cache publishes live in **EQ Item Scraper**, not here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EqResourceExpansion:
    name: str
    slug: str
    raidvendor: str  # absolute URL, or "" when no vendor page with items
    currency_fallback: str = ""
    # Lore-group item search for evolver pieces (not listed on raidgear.php).
    evolver: str = ""

    @property
    def host(self) -> str:
        return f"{self.slug}.eqresource.com"

    @property
    def raidarmor(self) -> str:
        return f"https://www.eqresource.com/{self.slug}/raidarmor.php"

    @property
    def raidgear(self) -> str:
        return f"https://www.eqresource.com/{self.slug}/raidgear.php"

    @property
    def spell_expac(self) -> str:
        return self.slug

    def raid_bis_dict(self) -> dict[str, str]:
        out: dict[str, str] = {
            "slug": self.slug,
            "host": self.host,
            "raidarmor": self.raidarmor,
            "raidgear": self.raidgear,
            "raidloot_source": self.name,
            "spell_expac": self.spell_expac,
        }
        if self.raidvendor:
            out["raidvendor"] = self.raidvendor
        if self.currency_fallback:
            out["currency_fallback"] = self.currency_fallback
        if self.evolver:
            out["evolver"] = self.evolver
        return out


def _vendor(slug: str, page: str) -> str:
    """www path: ``slug.eqresource.com`` often fails DNS on the web host."""
    return f"https://www.eqresource.com/{slug}/{page}"


# Newest-first among hosts confirmed to serve raidarmor.php with item links.
# Vendor URL: raidvendor.php when it has items, else raidvendorgood.php (SoR).
# Empty raidvendor means skip vendor scrape for that host.
EQRESOURCE_RAID_EXPANSIONS: tuple[EqResourceExpansion, ...] = (
    EqResourceExpansion(
        "Favors of Fortune",
        "fof",
        _vendor("fof", "raidvendor.php"),
        "Duplicitous Mark",
        evolver=(
            "https://items.eqresource.com/itemsearch.php"
            "?loregroup=Cloak%20of%20Fortune%27s%20Fool"
        ),
    ),
    EqResourceExpansion(
        "Shattering of Ro",
        "sor",
        _vendor("sor", "raidvendorgood.php"),
        "Forgotten Ruined Coin",
    ),
    EqResourceExpansion(
        "The Outer Brood",
        "tob",
        _vendor("tob", "raidvendor.php"),
        "Brood Coin",
    ),
    EqResourceExpansion(
        "Laurion's Song",
        "ls",
        _vendor("ls", "raidvendor.php"),
        "Laurion Coin",
    ),
    EqResourceExpansion(
        "Night of Shadows",
        "nos",
        _vendor("nos", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "Terror of Luclin",
        "tol",
        _vendor("tol", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "Claws of Veeshan",
        "cov",
        _vendor("cov", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "Torment of Velious",
        "tov",
        _vendor("tov", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "The Burning Lands",
        "tbl",
        _vendor("tbl", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "Ring of Scale",
        "ros",
        _vendor("ros", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "Empires of Kunark",
        "eok",
        _vendor("eok", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "The Broken Mirror",
        "tbm",
        "",
    ),
    EqResourceExpansion(
        "The Darkened Sea",
        "tds",
        _vendor("tds", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "Call of the Forsaken",
        "cotf",
        "",
    ),
    EqResourceExpansion(
        "Rain of Fear",
        "rof",
        _vendor("rof", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "Veil of Alaris",
        "voa",
        _vendor("voa", "raidvendor.php"),
    ),
    EqResourceExpansion(
        "House of Thule",
        "hot",
        "",
    ),
    EqResourceExpansion(
        "The Serpent's Spine",
        "tss",
        "",
    ),
)

EQRESOURCE_BY_SLUG: dict[str, EqResourceExpansion] = {
    e.slug: e for e in EQRESOURCE_RAID_EXPANSIONS
}

EQRESOURCE_BY_NAME: dict[str, EqResourceExpansion] = {
    e.name: e for e in EQRESOURCE_RAID_EXPANSIONS
}

# Spell search icon filename → canonical expansion name (Rk. III catalog).
SPELL_EXPANSION_BY_IMAGE: dict[str, str] = {
    f"{e.slug}.jpg": e.name for e in EQRESOURCE_RAID_EXPANSIONS
}


def build_raid_bis_by_expansion() -> dict[str, dict[str, str]]:
    return {e.name: e.raid_bis_dict() for e in EQRESOURCE_RAID_EXPANSIONS}


def scrapable_slugs() -> tuple[str, ...]:
    return tuple(e.slug for e in EQRESOURCE_RAID_EXPANSIONS)
