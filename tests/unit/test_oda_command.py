from pathlib import Path

import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.oda_command import OdaConfig, build_oda_command


def test_exact_command_with_unicode_paths(tmp_path):
    config = OdaConfig(Path("/bin/oda converter"), "v1")
    result = build_oda_command(config, tmp_path / "вход folder", tmp_path / "выход folder")
    assert result == ["/bin/oda converter", str(tmp_path / "вход folder"), str(tmp_path / "выход folder"),
                      "ACAD2018", "DXF", "0", "1"]
    assert all(isinstance(item, str) for item in result)


@pytest.mark.parametrize("version", ["", " ", "!bad"])
def test_config_validation(version):
    with pytest.raises(CadFailure):
        OdaConfig(Path("/bin/oda"), version)


def test_same_folders_rejected(tmp_path):
    with pytest.raises(CadFailure) as exc:
        build_oda_command(OdaConfig(Path("oda"), "v1"), tmp_path / "a" / ".." / "a", tmp_path / "a")
    assert exc.value.code == "ODA_FOLDERS_NOT_DISTINCT"
