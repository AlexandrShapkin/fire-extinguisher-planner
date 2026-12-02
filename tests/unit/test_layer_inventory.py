import ezdxf

from fire_planner.cad.layer_inventory import summarize_layers


def test_declared_layers_including_empty():
    doc = ezdxf.new()
    doc.layers.add("unused")
    assert {x.name for x in summarize_layers(doc)} >= {"0", "unused"}


def test_layer_counts_use_table_keys():
    doc = ezdxf.new()
    for name in ("Walls", "Straße", "Strasse"):
        doc.layers.add(name)
    for layer in ("walls", "Walls", "straße", "strasse", "strasse"):
        doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": layer})
    counts = {layer.name: layer.entity_count for layer in summarize_layers(doc)}
    assert (counts["Walls"], counts["Straße"], counts["Strasse"]) == (2, 1, 2)
