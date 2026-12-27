"""AppData root for EQGM caches (same folder as settings)."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from inventory_parser.character_column_order import settings_path

# Disk caches rebuilt on the next Generate Report (settings / weight overrides kept).
CACHE_FILENAMES: tuple[str, ...] = (
    "eqresource_aug_cache.json",
    "eqresource_expansion_cache.json",
    "eqresource_search_cache.json",
    "eqresource_gear_tier_cache.json",
    "eqresource_type18_catalog_cache.json",
    "eqresource_type18_item_meta_cache.json",
    "item_sockets_cache.json",
    "item_class_cache.json",
    "raidloot_cache.json",
    "raid_bis_catalog.json",
    "raid_bis_item_cache.json",
    # FoF Type 5 / Type 7 saved-search snapshots (same AppData + EQGM-Web cache/)
    "fof_type5_catalog.json",
    "fof_type7_catalog.json",
)
# SoR uses raid_bis_catalog.json; other expansions use raid_bis_catalog_{slug}.json. Group BiS uses group_bis_catalog*.json.
_RAID_BIS_CATALOG_NAME_RE = re.compile(
    r"^raid_bis_catalog(?:_[a-z0-9]+)?\.json$",
    re.IGNORECASE,
)
_GROUP_BIS_CATALOG_NAME_RE = re.compile(
    r"^group_bis_catalog(?:_[a-z0-9]+)?\.json$",
    re.IGNORECASE,
)
ICON_CACHE_DIRNAME = "item_icons"


def is_cache_json_filename(name: str) -> bool:
    """True for fixed CACHE_FILENAMES or per-expansion raid/group bis catalogs."""
    if name in CACHE_FILENAMES:
        return True
    return is_raid_bis_catalog_filename(name) or is_group_bis_catalog_filename(name)


def is_raid_bis_catalog_filename(name: str) -> bool:
    return bool(_RAID_BIS_CATALOG_NAME_RE.fullmatch(name or ""))


def is_group_bis_catalog_filename(name: str) -> bool:
    return bool(_GROUP_BIS_CATALOG_NAME_RE.fullmatch(name or ""))


def list_raid_bis_catalog_files(root: Path | None = None) -> list[Path]:
    base = root if root is not None else appdata_dir()
    return sorted(base.glob("raid_bis_catalog*.json"))


def list_group_bis_catalog_files(root: Path | None = None) -> list[Path]:
    base = root if root is not None else appdata_dir()
    return sorted(base.glob("group_bis_catalog*.json"))


def appdata_dir() -> Path:
    """Return the EQGM data directory (caches + settings parent).

    When ``EQGM_APPDATA`` is set, use that path (EQGM Web points it at repo ``cache/``
    so newly fetched catalog JSON can be committed to GitHub).
    """
    override = os.environ.get("EQGM_APPDATA", "").strip()
    if override:
        root = Path(override).expanduser()
        if not root.is_absolute():
            root = Path.cwd() / root
        root = root.resolve()
    else:
        root = settings_path().parent
    root.mkdir(parents=True, exist_ok=True)
    return root


def clear_disk_caches() -> dict:
    """Delete AppData catalog/item/icon caches. Does not touch settings or weight overrides."""
    root = appdata_dir()
    deleted: list[str] = []
    errors: list[str] = []

    # Fixed names plus any raid/group_bis_catalog_{slug}.json expansions.
    to_delete = {root / name for name in CACHE_FILENAMES}
    to_delete.update(list_raid_bis_catalog_files(root))
    to_delete.update(list_group_bis_catalog_files(root))
    for path in sorted(to_delete, key=lambda item: item.name.casefold()):
        if not path.exists():
            continue
        try:
            path.unlink()
            deleted.append(path.name)
        except OSError as exc:
            errors.append(f"{path.name}: {exc}")

    icons = root / ICON_CACHE_DIRNAME
    if icons.exists():
        try:
            shutil.rmtree(icons)
            deleted.append(ICON_CACHE_DIRNAME)
        except OSError as exc:
            errors.append(f"{ICON_CACHE_DIRNAME}: {exc}")

    return {
        "ok": len(errors) == 0,
        "deleted": deleted,
        "errors": errors,
    }
