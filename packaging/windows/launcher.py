"""Frozen Windows entry point for the local GUI.

The GUI owns the application contract.  This wrapper only supplies a safe,
per-user data location when the caller did not choose one.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import importlib
import urllib.error
import http.client
import webbrowser
from pathlib import Path


def _manual_contract_available() -> bool:
    try:
        trace = importlib.import_module("fire_planner.geometry.manual_trace")
        place = importlib.import_module("fire_planner.cli.place_command")
        return callable(getattr(trace, "apply_manual_trace", None)) and callable(
            getattr(place, "run_place", None)
        )
    except ImportError:
        return False


def _manual_place_worker(arguments: list[str]) -> int:
    if not _manual_contract_available():
        raise SystemExit("MANUAL_CLI_UNAVAILABLE: manual placement contract is not installed")

    # Keep the frozen worker on the same in-process CLI composition root as
    # `python -m fire_planner place`; never execute a user-selected program.
    from fire_planner.__main__ import main as cli_main

    # `arguments` is the typed producer contract from local/adapter.py.
    # Preserve every option (including future settings options) rather than
    # translating it to the legacy --review-only interface.
    return cli_main(["place", *arguments])


def _preview_worker(arguments: list[str]) -> int:
    from fire_planner.local.preview_worker import main as preview_main

    return preview_main(arguments)


def main() -> int:
    arguments = list(sys.argv[1:])
    if arguments and arguments[0] == "--preview-worker":
        return _preview_worker(arguments[1:])
    if arguments and arguments[0] == "--manual-place-worker":
        return _manual_place_worker(arguments[1:])

    data_dir = os.environ.get("FIRE_PLANNER_DATA_ROOT")
    if not data_dir:
        data_dir = str(Path(os.environ["LOCALAPPDATA"]) / "FirePlanner")
        os.environ["FIRE_PLANNER_DATA_ROOT"] = data_dir
    Path(data_dir).mkdir(parents=True, exist_ok=True)

    from fire_planner.local.launcher import main as gui_main

    no_browser = "--no-browser" in arguments or os.environ.get("FIRE_PLANNER_NO_BROWSER") == "1"
    if "--no-browser" in arguments:
        arguments.remove("--no-browser")
    sys.argv = [sys.argv[0], *arguments]
    if no_browser:
        result = gui_main()
        return int(result) if result is not None else 0

    server_error: list[BaseException] = []

    def serve() -> None:
        try:
            gui_main()
        except BaseException as exc:  # propagate readiness failure below
            server_error.append(exc)

    server = threading.Thread(target=serve, name="fire-planner-gui", daemon=True)
    server.start()
    host = "127.0.0.1"
    port = 8765
    for index, value in enumerate(arguments):
        if value == "--host" and index + 1 < len(arguments):
            host = arguments[index + 1]
        if value == "--port" and index + 1 < len(arguments):
            port = int(arguments[index + 1])
    url = f"http://{host}:{port}/"
    for _ in range(40):
        if server_error:
            raise server_error[0]
        try:
            connection = http.client.HTTPConnection(host, port, timeout=0.25)
            connection.request("GET", "/")
            connection.getresponse().close()
            connection.close()
            webbrowser.open(url)
            break
        except (OSError, urllib.error.URLError):
            time.sleep(0.25)
    else:
        raise RuntimeError("GUI loopback server did not become ready")
    server.join()
    result = 0
    return int(result) if result is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
