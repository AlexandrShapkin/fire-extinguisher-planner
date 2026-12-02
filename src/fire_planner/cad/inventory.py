"""Composition of parser-observed CAD inventories; no scale, room, or floor inference."""
from collections import Counter

from ezdxf.document import Drawing

from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.cad.block_inventory import summarize_blocks
from fire_planner.cad.inventory_types import CadInventory
from fire_planner.cad.layer_inventory import summarize_layers
from fire_planner.cad.layout_inventory import summarize_layouts


def _table_key(name: object) -> str:
    return str(name).lower()


def _all_containers(doc: Drawing):
    for layout in doc.layouts:
        yield layout
    for block in doc.blocks:
        if not block.is_any_layout:
            yield block


def inspect_dxf(doc: Drawing) -> CadInventory:
    """Compose deterministic summaries and warnings without mutating the source drawing."""
    layouts = summarize_layouts(doc)
    layers = summarize_layers(doc)
    blocks = summarize_blocks(doc)
    declared_layers = {_table_key(item.name) for item in layers}
    declared_blocks = {_table_key(item.name) for item in blocks}
    undeclared_layers: set[str] = set()
    undeclared_blocks: set[str] = set()
    proxy_count = 0
    for container in _all_containers(doc):
        for entity in container:
            layer = entity.dxf.get("layer", "0")
            if _table_key(layer) not in declared_layers:
                undeclared_layers.add(layer)
            kind = entity.dxftype()
            if kind in {"ACAD_PROXY_ENTITY", "ACAD_PROXY_OBJECT"}:
                proxy_count += 1
            if kind == "INSERT":
                target = entity.dxf.get("name")
                if _table_key(target) not in declared_blocks:
                    undeclared_blocks.add(target)
    diagnostics = []
    if undeclared_layers:
        names = tuple(sorted(undeclared_layers))
        diagnostics.append(Diagnostic("LAYER_UNDECLARED", Severity.WARNING,
                                      f"Undeclared layers: {', '.join(names)}",
                                      tuple(f"layer:{name}" for name in names)))
    if undeclared_blocks:
        names = tuple(sorted(undeclared_blocks))
        diagnostics.append(Diagnostic("BLOCK_UNDECLARED", Severity.WARNING,
                                      f"Undeclared blocks: {', '.join(names)}",
                                      tuple(f"block:{name}" for name in names)))
    xrefs = tuple(item.name for item in blocks if item.is_xref)
    if xrefs:
        diagnostics.append(Diagnostic("XREF_REQUIRES_REVIEW", Severity.WARNING,
                                      f"XREF blocks: {', '.join(xrefs)}"))
    if proxy_count:
        diagnostics.append(Diagnostic("PROXY_ENTITY_PRESENT", Severity.WARNING,
                                      f"Proxy entities: {proxy_count}"))
    raw_units = doc.header.get("$INSUNITS")
    insunits = raw_units if isinstance(raw_units, int) and not isinstance(raw_units, bool) else None
    if insunits is None or insunits == 0:
        diagnostics.append(Diagnostic("INSUNITS_MISSING", Severity.INFO,
                                      "INSUNITS is missing or zero; units are a hint only"))
    if sum(item.entity_count > 0 for item in layouts) > 1:
        diagnostics.append(Diagnostic("LAYOUTS_MULTIPLE", Severity.INFO,
                                      "Multiple layouts contain entities"))
    diagnostics.sort(key=lambda item: (item.code, item.message))
    return CadInventory(doc.dxfversion, insunits, layouts, layers, blocks, tuple(diagnostics))
