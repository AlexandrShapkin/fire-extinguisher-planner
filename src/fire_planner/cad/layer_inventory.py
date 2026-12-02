"""Layer inventory counts parser-observed objects, not semantic or geometry coverage."""
from collections import Counter

from ezdxf.document import Drawing

from fire_planner.cad.inventory_types import LayerSummary


def _table_key(name: object) -> str:
    return str(name).lower()


def summarize_layers(doc: Drawing) -> tuple[LayerSummary, ...]:
    """Summarize declared layers across top-level layout entities only."""
    counts: Counter[str] = Counter()
    for layout in doc.layouts:
        for entity in layout:
            counts[_table_key(entity.dxf.get("layer", "0"))] += 1
    result = (LayerSummary(layer.dxf.name, counts[_table_key(layer.dxf.name)],
                           layer.is_off(), layer.is_frozen())
              for layer in doc.layers)
    return tuple(sorted(result, key=lambda item: item.name))
