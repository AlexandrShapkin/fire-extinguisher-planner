"""Layout summaries count parser-observed top-level objects; a layout is not a floor."""
from collections import Counter

from ezdxf.document import Drawing

from fire_planner.cad.inventory_types import LayoutSummary


def summarize_layouts(doc: Drawing) -> tuple[LayoutSummary, ...]:
    """Summarize every layout without expanding inserts or inferring floors."""
    result = []
    for layout in doc.layouts:
        entities = list(layout)
        counts = Counter(entity.dxftype() for entity in entities)
        result.append(LayoutSummary(layout.name, len(entities),
                                    tuple(sorted(counts.items())),
                                    counts.get("VIEWPORT", 0)))
    return tuple(sorted(result, key=lambda item: item.name))
