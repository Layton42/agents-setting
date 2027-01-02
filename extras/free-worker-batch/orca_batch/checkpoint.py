"""Git dirty-path inspection, batch resume checkpoints, and opt-in context packing."""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .compact_wire import normalize_rel_path, resolve_strict_chg
from .contract import CONTRACT_KEYS, has_contract
from .dlp_guard import SENSITIVE_FILENAME_RE

KST = timezone(timedelta(hours=9))


def _normalize_git_path(raw: str) -> str:
    return normalize_rel_path(raw)


def _git_changed_paths(cwd: str, before_dirty: set[str], before_head: str) -> list[str]:
    """Paths changed since the snapshot, including edits the worker committed itself."""
    changed = _git_dirty_paths(cwd) - before_dirty
    if before_head != "NO_GIT" and _git_head_sha(cwd) != before_head:
        res = subprocess.run(
            ["git", "-c", "core.quotePath=false", "diff", "--name-only", before_head, "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        changed |= {_normalize_git_path(ln) for ln in (res.stdout or "").splitlines() if ln.strip()}
    return sorted(changed)


def _git_dirty_paths(cwd: str) -> set[str]:
    # quotePath=false keeps non-ASCII names readable; "all" lists files inside new directories.
    res = subprocess.run(
        ["git", "-c", "core.quotePath=false", "status", "--porcelain", "--untracked-files=all"],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        return set()
    out: set[str] = set()
    for ln in (res.stdout or "").splitlines():
        if len(ln) <= 3:
            continue
        raw = ln[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ")[-1].strip()
        out.add(_normalize_git_path(raw))
    return out


def _git_head_sha(cwd: str) -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "NO_GIT"


def compute_task_input_hash(task: dict[str, Any], compact_enabled: bool) -> str:
    cwd = str(task.get("cwd") or os.getcwd())
    payload = {
        "model": str(task.get("model") or "litellm-free/worker-flint"),
        "fallback_model": task.get("fallback_model"),
        "prompt": str(task.get("prompt") or "").strip(),
        "allowed_paths": sorted(str(x) for x in (task.get("allowed_paths") or [])),
        "verify_cmd": task.get("verify_cmd"),
        "preflight_cmd": task.get("preflight_cmd"),
        "files": [str(x) for x in (task.get("files") or [])],
        "compact_enabled": bool(compact_enabled),
        "context_pack": task.get("context_pack"),
        "git_head": _git_head_sha(cwd),
    }
    if has_contract(task):
        payload["contract"] = {k: task.get(k) for k in CONTRACT_KEYS}
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def compute_paths_state_hash(cwd: str, paths: list[str]) -> str:
    root = Path(cwd)
    h = hashlib.sha256()
    normed = sorted({
        normalize_rel_path(str(p))
        for p in paths
        if str(p).strip()
    })
    for rel in normed:
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        p = Path(rel)
        if not p.is_absolute():
            p = root / p
        if not p.exists():
            h.update(b"MISSING\0")
        elif p.is_dir():
            h.update(b"DIR\0")
            for sub in sorted(p.rglob("*")):
                if sub.is_file():
                    try:
                        sub_rel = sub.relative_to(root).as_posix()
                    except ValueError:
                        sub_rel = str(sub)
                    h.update(sub_rel.encode("utf-8"))
                    h.update(b"\0")
                    try:
                        h.update(hashlib.sha256(sub.read_bytes()).digest())
                    except OSError:
                        h.update(b"UNREADABLE")
                    h.update(b"\0")
        else:
            try:
                h.update(hashlib.sha256(p.read_bytes()).digest())
            except OSError:
                h.update(b"UNREADABLE")
            h.update(b"\0")
    return h.hexdigest()


class BatchCheckpointStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {"version": 1, "tasks": {}}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("tasks"), dict):
                self._data = loaded
        except Exception:
            self._data = {"version": 1, "tasks": {}}

    def try_resume(
        self,
        task: dict[str, Any],
        compact_enabled: bool,
    ) -> dict[str, Any] | None:
        task_id = str(task.get("id") or task.get("name") or "task")
        cwd = str(task.get("cwd") or os.getcwd())
        allowed_paths = [str(x) for x in (task.get("allowed_paths") or [])]
        with self._lock:
            entry = self._data.get("tasks", {}).get(task_id)
            if not isinstance(entry, dict):
                return None
            if entry.get("status") != "ok" or entry.get("verify_ok") is False:
                return None
            expected_input = compute_task_input_hash(task, compact_enabled)
            if entry.get("input_hash") != expected_input:
                return None
            tracked = list(allowed_paths) + [str(x) for x in (entry.get("changed_files") or [])]
            current_post = compute_paths_state_hash(cwd, tracked)
            if entry.get("post_state_hash") != current_post:
                return None
            cached_res = dict(entry.get("result") or {})
            if cached_res.get("chg_mismatch") and resolve_strict_chg(task):
                return None
        cached_res["id"] = task_id
        cached_res["status"] = "ok"
        cached_res["resumed_from_cache"] = True
        cached_res["elapsed_s"] = 0.0
        cached_res["cost"] = 0.0
        cached_res["tokens"] = {}
        return cached_res

    def record(
        self,
        task: dict[str, Any],
        compact_enabled: bool,
        result: dict[str, Any],
    ) -> None:
        task_id = str(task.get("id") or task.get("name") or "task")
        cwd = str(task.get("cwd") or os.getcwd())
        allowed_paths = [str(x) for x in (task.get("allowed_paths") or [])]
        changed_files = [str(x) for x in (result.get("changed_files") or [])]
        tracked = list(allowed_paths) + changed_files
        entry = {
            "status": result.get("status"),
            "verify_ok": result.get("verify_ok"),
            "input_hash": compute_task_input_hash(task, compact_enabled),
            "post_state_hash": compute_paths_state_hash(cwd, tracked),
            "changed_files": changed_files,
            "updated_at": datetime.now(KST).isoformat(),
            "result": result,
        }
        with self._lock:
            self._data.setdefault("tasks", {})[task_id] = entry
            self._save_locked()

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".batch-state-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as fp:
                json.dump(self._data, fp, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def _build_opt_in_context_pack(
    cwd: str,
    cfg: dict[str, Any],
    allowed_paths: list[str] | None = None,
    is_open_track: bool = False,
    packer_path: Path | None = None,
) -> tuple[str | None, str | None]:
    targets = [str(x) for x in (cfg.get("targets") or []) if str(x).strip()]
    brain_refs = [str(x) for x in (cfg.get("brain_refs") or []) if str(x).strip()]
    lessons_paths = [str(x) for x in (cfg.get("lessons_paths") or []) if str(x).strip()]
    include_lessons = bool(cfg.get("include_lessons", False))

    for p in [*targets, *lessons_paths]:
        if SENSITIVE_FILENAME_RE.search(p):
            return None, f"sensitive filename blocked in context_pack request: {p}"

    if not targets and not brain_refs and not lessons_paths and not include_lessons:
        return None, None

    resolved_packer = packer_path or (Path(__file__).resolve().parent.parent / "pack-context.py")
    if not resolved_packer.is_file():
        return None, f"pack-context.py not found at {resolved_packer}"
    try:
        spec = importlib.util.spec_from_file_location("_orca_pack_context", resolved_packer)
        if spec is None or spec.loader is None:
            return None, "failed to load pack-context.py spec"
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        candidate_kwargs: dict[str, Any] = {
            "cwd": cwd,
            "targets": targets,
            "symbols": [str(s) for s in (cfg.get("symbols") or []) if str(s).strip()] or None,
            "max_related": int(cfg.get("max_related", 8)),
            "max_chars": int(cfg.get("max_chars", 4000)),
            "include_snippets": bool(cfg.get("include_snippets", False)),
            "brain_refs": brain_refs or None,
            "brain_root": cfg.get("brain_root"),
            "track_mode": "open" if is_open_track else "zdr",
            "max_brain_chars": cfg.get("max_brain_chars"),
            "lessons_paths": lessons_paths or None,
            "include_lessons": include_lessons,
            "match_paths": cfg.get("match_paths") or allowed_paths,
            "max_lessons": cfg.get("max_lessons"),
            "max_lessons_chars": cfg.get("max_lessons_chars"),
        }
        try:
            params = inspect.signature(mod.build_context_pack).parameters
            if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                supported = set(candidate_kwargs)
            else:
                supported = set(params)
        except (TypeError, ValueError):
            supported = set(candidate_kwargs)
        kwargs = {k: v for k, v in candidate_kwargs.items() if k in supported}
        pack = mod.build_context_pack(**kwargs)
        return str(pack.get("rendered_text") or "").strip() or None, None
    except Exception as exc:
        return None, f"context_pack failed: {exc}"
