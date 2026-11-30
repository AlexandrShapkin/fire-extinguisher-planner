import ezdxf
import pytest
from fixtures.cad_factory import write_rect_plan


@pytest.mark.parametrize("code,u", [(4, 1000), (5, 100), (6, 1)])
def test_metric_equivalent_fixture(tmp_path, code, u):
    path = write_rect_plan(tmp_path / "rectangle.dxf", insunits=code, units_per_m=u)
    doc = ezdxf.readfile(path)
    assert doc.header["$INSUNITS"] == code
    model = doc.modelspace()
    poly = model.query("LWPOLYLINE")[0]
    assert poly.closed
    assert poly.dxf.layer == "ARCH-17"
    points = list(poly.get_points("xy"))
    area = abs(sum(
        x * points[(i+1) % len(points)][1] - y * points[(i+1) % len(points)][0]
        for i, (x,y) in enumerate(points)
    )) / (2*u*u)
    assert area == pytest.approx(24)
    assert len(model.query("INSERT")) == 1
    assert len(model.query("TEXT")) == 1
    assert len(doc.layouts.get("Empty sheet")) == 0
