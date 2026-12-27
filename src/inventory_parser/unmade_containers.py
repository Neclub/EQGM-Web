"""Recommended EQ Traders container for NoS–FoF raid drops in Unmade Gear."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from inventory_parser.package_data import data_dir

CONTAINER_MAP_FILE = "unmade_containers.json"
EQTRADERS_ITEM_URL = "https://www.eqtraders.com/items/show_item.php?item={eqtc_id}"


@dataclass(frozen=True)
class ContainerOutput:
    name: str
    classes: frozenset[str]  # Empty = Class: ALL.


@dataclass(frozen=True)
class Container:
    name: str
    eqtc_id: int
    outputs: tuple[ContainerOutput, ...]

    @property
    def url(self) -> str:
        return EQTRADERS_ITEM_URL.format(eqtc_id=self.eqtc_id)

    def makes_any(self, names: set[str]) -> bool:
        return any(_normalize(output.name) in names for output in self.outputs)

    def fits_class(self, class_abbr: str) -> bool:
        """True when a finished item is restricted to (and includes) the class."""
        return any(class_abbr in output.classes for output in self.outputs)


@dataclass(frozen=True)
class DropContainers:
    expansion: str
    kind: str  # armor / gear / weapon
    containers: tuple[Container, ...]


def _normalize(name: str) -> str:
    return " ".join((name or "").split()).casefold()


@lru_cache(maxsize=1)
def load_container_map() -> dict[str, DropContainers]:
    """Raid drop name (casefolded) → containers it goes in."""
    path = data_dir() / CONTAINER_MAP_FILE
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, DropContainers] = {}
    for drop_name, entry in payload.get("drops", {}).items():
        containers = tuple(
            Container(
                name=c["name"],
                eqtc_id=int(c["eqtc_id"]),
                outputs=tuple(
                    ContainerOutput(o["name"], frozenset(o.get("classes") or ()))
                    for o in c.get("outputs", [])
                ),
            )
            for c in entry.get("containers", [])
        )
        out[_normalize(drop_name)] = DropContainers(
            expansion=entry.get("expansion", ""),
            kind=entry.get("kind", ""),
            containers=containers,
        )
    return out


def recommend_container(
    item_name: str,
    class_abbr: str | None,
    bis_names: Iterable[str] = (),
) -> Container | None:
    """Container to make ``item_name`` into, or None when it can't be chosen.

    Armor linings have one container. Gear and weapon drops pick the container
    whose finished item is in ``bis_names`` (the slot's Raid BiS picks), else
    the only container restricted to the character's class.
    """
    entry = load_container_map().get(_normalize(item_name))
    if entry is None or not entry.containers:
        return None
    if len(entry.containers) == 1:
        return entry.containers[0]

    wanted = {_normalize(name) for name in bis_names if name}
    if wanted:
        for container in entry.containers:
            if container.makes_any(wanted):
                return container

    abbr = (class_abbr or "").strip().upper()
    if abbr:
        fits = [c for c in entry.containers if c.fits_class(abbr)]
        if len(fits) == 1:
            return fits[0]
    return None
