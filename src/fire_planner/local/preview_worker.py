"""Process entry point for bounded GUI source previews."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from .preview import MAX_PREVIEW_RESULT_BYTES, _build_preview_in_process


def main(arguments: list[str] | None = None) -> int:
    args = sys.argv[1:] if arguments is None else arguments
    result_path = Path(args[1]) if len(args) > 1 else Path("preview-result")
    try:
        if len(args) != 5:
            raise ValueError("Неверные аргументы preview worker")
        source_path, result_path = Path(args[0]), Path(args[1])
        filename, page_number = args[2], int(args[3])
        region = json.loads(args[4])
        if region is not None and not isinstance(region, dict):
            raise ValueError("Область preview имеет недопустимую форму")
        data = source_path.read_bytes()
        result = _build_preview_in_process(data, filename, page_number, region)
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
        if len(payload) > MAX_PREVIEW_RESULT_BYTES:
            raise ValueError("Результат preview превышает ограничение")
        result_path.write_bytes(payload)
        return 0
    except Exception as exc:
        payload = json.dumps({"error": {"message": str(exc)[:500]}},
                             ensure_ascii=False).encode("utf-8")
        try:
            if len(payload) <= MAX_PREVIEW_RESULT_BYTES:
                result_path.write_bytes(payload)
        except OSError:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
