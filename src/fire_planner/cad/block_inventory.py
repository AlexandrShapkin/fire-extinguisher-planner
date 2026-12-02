"""Block inventory counts inserts without recursive expansion or external dereferencing."""
from ezdxf.document import Drawing

from fire_planner.cad.inventory_types import BlockSummary


def _table_key(name: object) -> str:
    return str(name).lower()


def _is_insert(entity: object) -> bool:
    return entity.dxftype() == "INSERT"


def _containers(doc: Drawing):
    for layout in doc.layouts:
        yield layout
    for block in doc.blocks:
        if not block.is_any_layout:
            yield block


def summarize_blocks(doc: Drawing) -> tuple[BlockSummary, ...]:
    """Summarize declared non-layout blocks and inserts in each container."""
    definitions = [block for block in doc.blocks if not block.is_any_layout]
    result = []
    for block in definitions:
        name = block.name
        insert_count = sum(1 for container in _containers(doc)
                           for entity in container
                           if _is_insert(entity) and _table_key(entity.dxf.get("name", "")) == _table_key(name))
        flags = int(block.block.dxf.get("flags", 0) or 0)
        is_xref = bool(flags & 4)
        external = block.block.dxf.get("xref_path", None)
        result.append(BlockSummary(name, insert_count, is_xref,
                                   str(external) if is_xref and external is not None else None))
    return tuple(sorted(result, key=lambda item: item.name))
