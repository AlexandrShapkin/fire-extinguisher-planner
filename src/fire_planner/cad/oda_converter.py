"""Safe ODA DWG-to-DXF conversion adapter."""
import math
import os
import errno
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4

from fire_planner.cad.conversion_contract import ConversionResult
from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.cad.fingerprint import fingerprint
from fire_planner.cad.oda_command import OdaConfig, build_oda_command
from fire_planner.cad.process_runner import run_conversion_process
from fire_planner.cad.probe import SourceFormat, probe


class OdaConverter:
    def __init__(self, config: OdaConfig) -> None:
        self._config = config

    def convert(self, source: Path, output_dir: Path, *, timeout_s: float) -> ConversionResult:
        if (isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or
                not math.isfinite(timeout_s) or timeout_s <= 0):
            raise CadFailure("CONVERTER_TIMEOUT_INVALID", "Converter timeout is invalid")
        work_root: Path | None = None
        staged: Path | None = None
        try:
            if not isinstance(source, Path) or not source.is_file():
                raise CadFailure("CONVERSION_SOURCE_INVALID", "Conversion source is invalid")
            if not isinstance(output_dir, Path):
                raise CadFailure("CONVERSION_OUTPUT_DIR_INVALID", "Conversion output directory is invalid")
            if output_dir.exists() and not output_dir.is_dir():
                raise CadFailure("CONVERSION_OUTPUT_DIR_INVALID", "Conversion output directory is invalid")
            if output_dir.is_symlink():
                raise CadFailure("CONVERSION_OUTPUT_DIR_INVALID", "Conversion output directory is invalid")
            try:
                source_probe = probe(source)
            except CadFailure as exc:
                if exc.code != "SOURCE_READ_FAILED":
                    raise
                raise CadFailure("CONVERSION_IO_FAILED", "source read failed") from None
            if source_probe.format is not SourceFormat.DWG:
                raise CadFailure("CONVERSION_SOURCE_NOT_DWG", "Conversion source is not DWG")
            target = output_dir / f"{source.stem}.dxf"
            if target.exists():
                raise CadFailure("CONVERSION_TARGET_EXISTS", "Conversion target already exists")
            if output_dir.exists() and any(output_dir.iterdir()):
                raise CadFailure("CONVERSION_OUTPUT_DIR_NOT_EMPTY", "Conversion output directory is not empty")
            source_identity = source_probe.fingerprint
            work_root = Path(tempfile.mkdtemp(prefix="fire_planner_oda_"))
            in_dir, out_dir = work_root / "in", work_root / "out"
            in_dir.mkdir()
            out_dir.mkdir()
            shutil.copyfile(source, in_dir / source.name)
            run_conversion_process(
                build_oda_command(self._config, in_dir, out_dir),
                timeout_s=timeout_s, cwd=work_root,
            )
            outputs = [p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() == ".dxf"]
            if not outputs:
                raise CadFailure("CONVERSION_OUTPUT_MISSING", "Converter produced no DXF output")
            if len(outputs) > 1:
                raise CadFailure("CONVERSION_OUTPUT_AMBIGUOUS", "Converter produced multiple DXF outputs")
            if outputs[0].is_symlink():
                raise CadFailure("CONVERSION_OUTPUT_SYMLINK", "Converter produced a symlink")
            if fingerprint(source) != source_identity:
                raise CadFailure("SOURCE_CHANGED", "Source changed during conversion")
            output_dir.mkdir(parents=True, exist_ok=True)
            candidate = output_dir / f".fire_planner-{uuid4().hex}.tmp.dxf"
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            staged = candidate
            with os.fdopen(fd, "wb") as stream, outputs[0].open("rb") as source_stream:
                shutil.copyfileobj(source_stream, stream)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                read_dxf(staged)
            except CadFailure as exc:
                raise CadFailure("CONVERSION_OUTPUT_UNREADABLE", exc.message) from exc
            output_identity = fingerprint(staged)
            try:
                os.link(staged, target)
            except FileExistsError:
                raise CadFailure("CONVERSION_TARGET_EXISTS", "Conversion target already exists") from None
            except (OSError, AttributeError) as exc:
                if isinstance(exc, OSError) and exc.errno not in (errno.ENOTSUP, errno.EPERM, errno.EXDEV):
                    raise
                raise CadFailure("CONVERSION_PUBLISH_UNSUPPORTED",
                                 "atomic no-clobber publication is unavailable") from None
            diagnostics = [Diagnostic("CONVERSION_COMPLETED", Severity.INFO, "Conversion completed")]
            if self._config.version.strip().lower() in {"unknown", ""}:
                diagnostics.append(Diagnostic("CONVERTER_VERSION_UNKNOWN", Severity.WARNING, "Converter version is unknown"))
            return ConversionResult(target, self._config.version, source_identity, output_identity, tuple(diagnostics))
        except OSError:
            raise CadFailure("CONVERSION_IO_FAILED", "conversion filesystem operation failed") from None
        finally:
            if staged is not None:
                try:
                    os.unlink(staged)
                except OSError:
                    pass
            if work_root is not None:
                try:
                    shutil.rmtree(work_root)
                except OSError:
                    pass
