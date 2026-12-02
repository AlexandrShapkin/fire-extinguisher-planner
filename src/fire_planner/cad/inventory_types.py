"""Immutable parser-observed CAD inventory values, not a metric or floor model."""
from dataclasses import dataclass
from typing import Self

from fire_planner.cad.diagnostics import CadFailure, Diagnostic


def _failure(field: str, reason: str) -> None:
    raise CadFailure("INVENTORY_INVALID", f"{field}: {reason}")


def _count(field: str, value: object) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        _failure(field, "must be an int")
    if value < 0:
        _failure(field, "must be >= 0")


def _tuple_of(field: str, value: object, element_type: type) -> None:
    if not isinstance(value, tuple):
        _failure(field, "must be a tuple")
    if any(not isinstance(item, element_type) for item in value):
        _failure(field, f"must contain {element_type.__name__}")


@dataclass(frozen=True)
class LayoutSummary:
    name: str
    entity_count: int
    type_counts: tuple[tuple[str, int], ...]
    viewport_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            _failure("name", "must be a str")
        _count("entity_count", self.entity_count)
        _count("viewport_count", self.viewport_count)
        if not isinstance(self.type_counts, tuple):
            _failure("type_counts", "must be a tuple")
        names: list[str] = []
        for item in self.type_counts:
            if not isinstance(item, tuple) or len(item) != 2:
                _failure("type_counts", "items must be 2-tuples")
            name, count = item
            if not isinstance(name, str):
                _failure("type_counts", "type names must be str")
            _count("type_counts", count)
            names.append(name)
        if names != sorted(names) or len(names) != len(set(names)):
            _failure("type_counts", "must be strictly sorted with no duplicates")

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "entity_count": self.entity_count,
                "type_counts": [[n, c] for n, c in self.type_counts],
                "viewport_count": self.viewport_count}


@dataclass(frozen=True)
class LayerSummary:
    name: str
    entity_count: int
    is_off: bool
    is_frozen: bool

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            _failure("name", "must be a str")
        _count("entity_count", self.entity_count)
        if type(self.is_off) is not bool:
            _failure("is_off", "must be a bool")
        if type(self.is_frozen) is not bool:
            _failure("is_frozen", "must be a bool")

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "entity_count": self.entity_count,
                "is_off": self.is_off, "is_frozen": self.is_frozen}


@dataclass(frozen=True)
class BlockSummary:
    name: str
    insert_count: int
    is_xref: bool
    external_ref: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            _failure("name", "must be a str")
        _count("insert_count", self.insert_count)
        if type(self.is_xref) is not bool:
            _failure("is_xref", "must be a bool")
        if self.external_ref is not None and not isinstance(self.external_ref, str):
            _failure("external_ref", "must be None or str")

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "insert_count": self.insert_count,
                "is_xref": self.is_xref, "external_ref": self.external_ref}


def _diagnostic_dict(diagnostic: Diagnostic) -> dict[str, object]:
    return {"code": diagnostic.code, "severity": diagnostic.severity.value,
            "message": diagnostic.message, "entity_refs": list(diagnostic.entity_refs)}


@dataclass(frozen=True)
class CadInventory:
    dxf_version: str
    insunits: int | None
    layouts: tuple[LayoutSummary, ...]
    layers: tuple[LayerSummary, ...]
    block_refs: tuple[BlockSummary, ...]
    diagnostics: tuple[Diagnostic, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.dxf_version, str) or not self.dxf_version:
            _failure("dxf_version", "must be a non-empty str")
        if self.insunits is not None:
            if not isinstance(self.insunits, int) or isinstance(self.insunits, bool):
                _failure("insunits", "must be None or an int")
            if self.insunits < 0:
                _failure("insunits", "must be >= 0")
        _tuple_of("layouts", self.layouts, LayoutSummary)
        _tuple_of("layers", self.layers, LayerSummary)
        _tuple_of("block_refs", self.block_refs, BlockSummary)
        _tuple_of("diagnostics", self.diagnostics, Diagnostic)

    def to_dict(self) -> dict[str, object]:
        return {"dxf_version": self.dxf_version, "insunits": self.insunits,
                "layouts": [item.to_dict() for item in self.layouts],
                "layers": [item.to_dict() for item in self.layers],
                "block_refs": [item.to_dict() for item in self.block_refs],
                "diagnostics": [_diagnostic_dict(item) for item in self.diagnostics]}
