import ezdxf

from fire_planner.cad.block_inventory import summarize_blocks


def test_unused_block_is_reported():
    doc = ezdxf.new()
    doc.blocks.new("unused")
    assert any(x.name == "unused" and x.insert_count == 0 for x in summarize_blocks(doc))


def test_insert_counts_use_table_keys():
    doc = ezdxf.new()
    for name in ("DOOR", "Straße", "Strasse"):
        doc.blocks.new(name)
    for name in ("door", "straße", "strasse", "strasse"):
        doc.modelspace().add_blockref(name, (0, 0))
    counts = {block.name: block.insert_count for block in summarize_blocks(doc)}
    assert counts == {"DOOR": 1, "Straße": 1, "Strasse": 2}
