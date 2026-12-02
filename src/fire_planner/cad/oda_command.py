"""ODA command construction.

Contract source: https://www.opendesign.com/guestfiles/oda_file_converter
Verified against installed ezdxf 1.4.4 addons/odafc.py argument order.
No real converter was exercised on this machine (NOT_RUN).
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re

from fire_planner.cad.diagnostics import CadFailure


@dataclass(frozen=True)
class OdaConfig:
    executable: Path
    version: str

    def __post_init__(self) -> None:
        if not isinstance(self.executable, Path) or not str(self.executable):
            raise CadFailure("ODA_EXECUTABLE_INVALID", "ODA executable is invalid")
        if (not isinstance(self.version, str) or
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}", self.version.strip())):
            raise CadFailure("ODA_VERSION_INVALID", "ODA version is invalid")


def build_oda_command(config: OdaConfig, input_dir: Path, output_dir: Path) -> list[str]:
    """Build the isolated-folder command; the optional filter is deliberately omitted.

    The input folder holds exactly one DWG.  Executable existence is checked by
    the adapter/runner, not here, so this function remains pure and portable.
    """
    if not isinstance(input_dir, Path) or not isinstance(output_dir, Path):
        raise CadFailure("ODA_FOLDERS_INVALID", "ODA folders must be Paths")
    if os.path.normcase(input_dir.resolve()) == os.path.normcase(output_dir.resolve()):
        raise CadFailure("ODA_FOLDERS_NOT_DISTINCT", "ODA folders must differ")
    return [str(config.executable), str(input_dir), str(output_dir), "ACAD2018", "DXF", "0", "1"]
