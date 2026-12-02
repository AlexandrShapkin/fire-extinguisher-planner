import ezdxf

from fire_planner.cad.layout_inventory import summarize_layouts


def test_layouts_sorted_and_empty_preserved():
    doc = ezdxf.new()
    doc.layouts.new("Z")
    doc.layouts.new("Ä")
    assert [x.name for x in summarize_layouts(doc)] == sorted([x.name for x in doc.layouts])
