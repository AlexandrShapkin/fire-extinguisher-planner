import ezdxf

from fire_planner.cad.inventory import inspect_dxf


def test_inventory_is_repeatable():
    doc = ezdxf.new()
    assert inspect_dxf(doc) == inspect_dxf(doc)


def test_undeclared_names_use_table_keys():
    doc = ezdxf.new()
    doc.layers.add("Straße")
    doc.blocks.new("Straße")
    for name in ("straße", "Strasse"):
        doc.modelspace().add_blockref(name, (0, 0), dxfattribs={"layer": name})
    refs = {item.code: item.entity_refs for item in inspect_dxf(doc).diagnostics}
    assert refs["LAYER_UNDECLARED"] == ("layer:Strasse",)
    assert refs["BLOCK_UNDECLARED"] == ("block:Strasse",)
