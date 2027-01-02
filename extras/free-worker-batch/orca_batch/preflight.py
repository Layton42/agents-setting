"""Sequential preflight_cmd gate that runs before the parallel worker pool."""

from __future__ import annotations

import os
import time
from typing import Any

from .compact_wire import run_verify_detailed


def run_preflight_gate(
    indexed_tasks: list[tuple[int, dict[str, Any]]],
    default_timeout_s: int,
) -> dict[int, dict[str, Any]]:
    """Run each distinct (cwd, preflight_cmd) once, in order.

    Returns {task index: failed result}. Tasks without preflight_cmd, or whose
    command exits 0, are absent from the mapping and may launch.
    """
    outcomes: dict[tuple[str, str], tuple[str | None, float]] = {}
    blocked: dict[int, dict[str, Any]] = {}
    for idx, task in indexed_tasks:
        cmd = str(task.get("preflight_cmd") or "").strip()
        if not cmd:
            continue
        cwd = str(task.get("cwd") or os.getcwd())
        key = (os.path.normcase(os.path.abspath(cwd)), cmd)
        if key not in outcomes:
            timeout_s = int(task.get("preflight_timeout_s") or default_timeout_s)
            started = time.monotonic()
            try:
                ok, summary, _raw = run_verify_detailed(cmd, cwd=cwd, timeout_s=timeout_s)
                error = None if ok else (summary or "non-zero exit with no output")
            except OSError as exc:
                error = str(exc)
            outcomes[key] = (error, round(time.monotonic() - started, 2))
        error, elapsed_s = outcomes[key]
        if error is not None:
            blocked[idx] = {
                "id": str(task.get("id") or task.get("name") or "task"), "status": "preflight_failed",
                "model_used": None, "fallback_used": False, "attempts": 0, "elapsed_s": elapsed_s,
                "verify_ok": None, "output": "", "cost": 0.0,
                "error": f"preflight_cmd failed, worker not launched (`{cmd}`): {error}",
            }
    return blocked
