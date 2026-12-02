import json
from dataclasses import FrozenInstanceError

import pytest

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.inventory_types import CadInventory, LayoutSummary


def test_values_are_frozen_and_serializable():
    value = LayoutSummary("Model", 0, (), 0)
    with pytest.raises(FrozenInstanceError):
        value.name = "x"
    inventory = CadInventory("AC1032", 0, (value,), (), (),
                             (Diagnostic("X", Severity.INFO, "ok"),))
    json.dumps(inventory.to_dict(), allow_nan=False)


def test_invalid_values_rejected():
    with pytest.raises(CadFailure):
        LayoutSummary("x", True, (), 0)
    with pytest.raises(CadFailure):
        LayoutSummary("x", 0, (("Z", 1), ("A", 1)), 0)
