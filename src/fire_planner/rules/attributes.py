"""Typed room inputs with explicit unknown values."""
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite


class FireClass(StrEnum):
    A = "A"; B = "B"; C = "C"; D = "D"; E = "E"; F = "F"


@dataclass(frozen=True)
class RoomFireAttributes:
    fire_classes: frozenset[FireClass]
    purpose: str | None = None
    category: str | None = None
    aupt: bool | None = None
    area_m2: float | None = None
    floor_count: int | None = None
    def __post_init__(self):
        if self.area_m2 is not None and (not isfinite(self.area_m2) or self.area_m2 <= 0):
            raise ValueError("AREA_INVALID")
        if self.floor_count is not None and self.floor_count <= 0:
            raise ValueError("FLOOR_COUNT_INVALID")
    def as_mapping(self):
        return {"fire_classes": self.fire_classes, "purpose": self.purpose, "category": self.category,
                "aupt": self.aupt, "area_m2": self.area_m2, "floor_count": self.floor_count}
