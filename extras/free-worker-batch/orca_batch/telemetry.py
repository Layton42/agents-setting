"""Explicit gateway header wiring, actual-model tracking, output offloading, and timeout incident logging."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .compact_wire import parse_a2a_compact

KST = timezone(timedelta(hours=9))
DEFAULT_AUDIT_LOG_DIR = Path(r"D:\Orca\orca-tools\litellm-free\logs")
DEFAULT_ARTIFACT_DIR = DEFAULT_AUDIT_LOG_DIR / "batch-outputs"
DEFAULT_TIMEOUT_LOG = DEFAULT_AUDIT_LOG_DIR / "timeout-incidents.jsonl"
DEFAULT_OPENCODE_CFG = Path.home() / ".config" / "opencode" / "opencode.json"
DEFAULT_MAX_INLINE_OUTPUT = 800
DEFAULT_AM_SETTLE_S = 0.35

_AM_START_SLACK_S = 0.05
_AM_END_SLACK_S = 0.60
_ARTIFACT_SEQ_LOCK = threading.Lock()
_ARTIFACT_SEQ = 0
_TIMEOUT_LOG_LOCK = threading.Lock()


def build_opencode_env(
    task_id: str | None,
    worktree: str | None = None,
    base_env: dict[str, str] | None = None,
    opencode_cfg_path: Path = DEFAULT_OPENCODE_CFG,
) -> dict[str, str] | None:
    """Return an explicit env dict injecting x-orca-task-id/worktree headers into OPENCODE_CONFIG_CONTENT."""
    if not task_id:
        return base_env
    tid = str(task_id)[:128]
    wt = str(worktree)[:128] if worktree else ""
    new_env = dict(os.environ if base_env is None else base_env)

    overlay: dict[str, Any] = {}
    existing = new_env.get("OPENCODE_CONFIG_CONTENT")
    if existing:
        try:
            parsed = json.loads(existing)
            if isinstance(parsed, dict):
                overlay = parsed
        except Exception:
            overlay = {}

    prov = overlay.setdefault("provider", {})
    if not isinstance(prov, dict):
        prov = {}
        overlay["provider"] = prov
    lf = prov.setdefault("litellm-free", {})
    if not isinstance(lf, dict):
        lf = {}
        prov["litellm-free"] = lf
    opts = lf.setdefault("options", {})
    if not isinstance(opts, dict):
        opts = {}
        lf["options"] = opts

    if opencode_cfg_path.exists():
        try:
            gcfg = json.loads(opencode_cfg_path.read_text(encoding="utf-8"))
            gopts = ((gcfg.get("provider") or {}).get("litellm-free") or {}).get("options") or {}
            for k, v in gopts.items():
                if k != "headers":
                    opts.setdefault(k, v)
        except Exception:
            pass

    opts.setdefault("baseURL", "http://127.0.0.1:4000/v1")
    opts.setdefault("apiKey", "{env:LITELLM_MASTER_KEY}")

    hdrs = opts.setdefault("headers", {})
    if not isinstance(hdrs, dict):
        hdrs = {}
        opts["headers"] = hdrs
    hdrs["x-orca-task-id"] = tid
    if wt:
        hdrs["x-orca-worktree"] = wt
    new_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(overlay, ensure_ascii=False)
    return new_env


def _parse_utc(ts_str: Any) -> datetime | None:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def lookup_actual_models(
    start_epoch: float,
    end_epoch: float,
    overlapped: bool,
    log_dir: Path | None = None,
) -> dict[str, Any]:
    base_dir = Path(log_dir) if log_dir is not None else DEFAULT_AUDIT_LOG_DIR
    win_start = start_epoch - _AM_START_SLACK_S
    win_end = min(end_epoch + _AM_END_SLACK_S, time.time())
    window_utc = [
        datetime.fromtimestamp(win_start, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
        datetime.fromtimestamp(win_end, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
    ]

    dates: list[str] = []
    d_cur = datetime.fromtimestamp(win_start, tz=KST).date()
    d_end = datetime.fromtimestamp(win_end, tz=KST).date()
    while d_cur <= d_end:
        dates.append(d_cur.strftime("%Y%m%d"))
        d_cur += timedelta(days=1)

    existing = [base_dir / f"actual-models-{day}.jsonl" for day in dates if (base_dir / f"actual-models-{day}.jsonl").exists()]
    if not existing:
        return {
            "actual_models": [],
            "actual_model_match": "no_log",
            "actual_model_events": [],
            "actual_model_window_utc": window_utc,
        }

    matched: list[tuple[float, dict[str, Any]]] = []
    for p in existing:
        try:
            with p.open("r", encoding="utf-8-sig", errors="replace") as fp:
                for raw_line in fp:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    ts = _parse_utc(rec.get("ts_utc"))
                    if ts is None:
                        continue
                    ts_epoch = ts.timestamp()
                    if win_start <= ts_epoch <= win_end:
                        matched.append((ts_epoch, rec))
        except Exception:
            continue

    matched.sort(key=lambda item: item[0])

    actual_models: list[str] = []
    seen_models: set[str] = set()
    events_map: dict[tuple[Any, ...], dict[str, Any]] = {}
    for _, rec in matched:
        st = str(rec.get("status") or "unknown")
        alias = rec.get("model_alias")
        am = rec.get("actual_model")
        prov = rec.get("provider")
        et = rec.get("error_type")
        ts_kst = rec.get("ts_kst")
        if st == "success" and am and str(am) not in seen_models:
            seen_models.add(str(am))
            actual_models.append(str(am))
        key = (st, alias, am, prov, et)
        entry = events_map.get(key)
        if entry is None:
            events_map[key] = {
                "status": st,
                "model_alias": alias,
                "actual_model": am,
                "provider": prov,
                "error_type": et,
                "count": 1,
                "first_kst": ts_kst,
                "last_kst": ts_kst,
            }
        else:
            entry["count"] += 1
            if ts_kst:
                entry["last_kst"] = ts_kst

    events = sorted(events_map.values(), key=lambda e: str(e.get("first_kst") or ""))
    return {
        "actual_models": actual_models,
        "actual_model_match": "shared_window" if overlapped else "exclusive_window",
        "actual_model_events": events,
        "actual_model_window_utc": window_utc,
    }


def refine_payload_actual_models(
    payload: dict[str, Any],
    log_dir: Path | None = None,
) -> dict[str, Any]:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return payload
    base_dir = Path(log_dir) if log_dir is not None else DEFAULT_AUDIT_LOG_DIR
    for r in payload["results"]:
        if not isinstance(r, dict):
            continue
        tid = r.get("id")
        win = r.get("actual_model_window_utc")
        if not tid or not isinstance(win, list) or len(win) != 2:
            continue
        t0, t1 = _parse_utc(win[0]), _parse_utc(win[1])
        if not t0 or not t1:
            continue
        lo = t0 - timedelta(seconds=5)
        hi = t1 + timedelta(seconds=5)
        dates = sorted({
            lo.astimezone(KST).strftime("%Y%m%d"),
            hi.astimezone(KST).strftime("%Y%m%d"),
        })
        matched: list[dict[str, Any]] = []
        for d in dates:
            lp = base_dir / f"actual-models-{d}.jsonl"
            if not lp.exists():
                continue
            try:
                for line in lp.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    if rec.get("task_id") != tid:
                        continue
                    rt = _parse_utc(rec.get("ts_utc"))
                    if rt and lo <= rt <= hi:
                        matched.append(rec)
            except Exception:
                continue
        if not matched:
            continue

        grouped: dict[tuple[Any, ...], dict[str, Any]] = {}
        order: list[tuple[Any, ...]] = []
        actual_models: list[str] = []
        for rec in matched:
            key = (
                rec.get("status"),
                rec.get("model_alias"),
                rec.get("actual_model"),
                rec.get("backend_model"),
                rec.get("provider"),
                rec.get("error_type"),
                bool(rec.get("cache_hit", False)),
                rec.get("downgraded_from"),
            )
            if key not in grouped:
                grouped[key] = {
                    "status": rec.get("status"),
                    "model_alias": rec.get("model_alias"),
                    "actual_model": rec.get("actual_model"),
                    "backend_model": rec.get("backend_model"),
                    "provider": rec.get("provider"),
                    "error_type": rec.get("error_type"),
                    "cache_hit": bool(rec.get("cache_hit", False)),
                    "downgraded_from": rec.get("downgraded_from"),
                    "count": 0,
                    "first_kst": rec.get("ts_kst"),
                    "last_kst": rec.get("ts_kst"),
                }
                order.append(key)
            g = grouped[key]
            g["count"] += 1
            if rec.get("ts_kst"):
                g["last_kst"] = rec.get("ts_kst")
            if rec.get("status") == "success":
                am = rec.get("actual_model") or rec.get("backend_model") or rec.get("model_alias")
                if am and am not in actual_models:
                    actual_models.append(am)

        r["actual_models"] = actual_models
        r["actual_model_match"] = "exact_task_id"
        r["actual_model_events"] = [grouped[k] for k in order]
    return payload


class ActualModelTracker:
    """Thread-safe overlap tracker for mapping concurrent tasks to LiteLLM actual-model logs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[int] = set()
        self._overlapped: set[int] = set()
        self._seq = 0

    def begin(self) -> tuple[int, float]:
        with self._lock:
            self._seq += 1
            tok = self._seq
            self._active.add(tok)
            if len(self._active) > 1:
                self._overlapped.update(self._active)
        return tok, time.time()

    def finish(
        self,
        tok: int,
        start_epoch: float,
        settle_s: float = DEFAULT_AM_SETTLE_S,
        log_dir: Path | None = None,
    ) -> dict[str, Any]:
        end_epoch = time.time()
        try:
            if settle_s > 0:
                time.sleep(settle_s)
            with self._lock:
                overlapped = tok in self._overlapped
            return lookup_actual_models(start_epoch, end_epoch, overlapped, log_dir=log_dir)
        finally:
            with self._lock:
                self._active.discard(tok)
                self._overlapped.discard(tok)

    def discard(self, tok: int) -> None:
        with self._lock:
            self._active.discard(tok)
            self._overlapped.discard(tok)


def _safe_slug(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw or "task").strip())
    return (cleaned.strip("._-") or "task")[:64]


def _write_artifact_log(
    artifact_dir: Path | None,
    task_id: str,
    suffix: str,
    content: str,
) -> str | None:
    if artifact_dir is None or not content:
        return None
    global _ARTIFACT_SEQ
    with _ARTIFACT_SEQ_LOCK:
        _ARTIFACT_SEQ += 1
        seq = _ARTIFACT_SEQ
    now = datetime.now(KST)
    day_dir = Path(artifact_dir) / now.strftime("%Y%m%d")
    fname = f"{_safe_slug(task_id)}-{now.strftime('%H%M%S')}-{os.getpid()}-{seq}{suffix}.log"
    dest = day_dir / fname
    try:
        day_dir.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8", errors="replace")
        return str(dest)
    except OSError:
        return None


def _truncate_inline_output(raw: str, max_chars: int) -> tuple[str, bool]:
    if max_chars <= 0 or len(raw) <= max_chars:
        return raw, False
    marker = "\n... [truncated; see output_log_path] ...\n"
    if max_chars <= len(marker) + 20:
        return raw[:max_chars], True
    budget = max_chars - len(marker)
    head_len = int(budget * 0.6)
    tail_len = budget - head_len
    return raw[:head_len].rstrip() + marker + raw[-tail_len:].lstrip(), True


def _attach_telemetry(
    result: dict[str, Any],
    tokens: dict[str, Any],
    compact_enabled: bool,
    artifact_dir: Path | None = None,
    max_inline_output: int = DEFAULT_MAX_INLINE_OUTPUT,
    changed_files: list[str] | None = None,
) -> dict[str, Any]:
    result["tokens"] = tokens
    result["compact_enabled"] = compact_enabled
    if changed_files is not None:
        result["changed_files"] = list(changed_files)
    else:
        result.setdefault("changed_files", [])
    raw_out = str(result.get("output") or "")
    if compact_enabled:
        result.update(parse_a2a_compact(raw_out))
    else:
        result["output_chars"] = len(raw_out.strip())

    if raw_out.strip() and artifact_dir is not None:
        log_path = _write_artifact_log(artifact_dir, str(result.get("id") or "task"), "", raw_out)
        if log_path:
            result["output_log_path"] = log_path

    preview, truncated = _truncate_inline_output(raw_out, max_inline_output)
    result["output"] = preview
    result["output_truncated"] = truncated
    return result


def record_timeout_incident(
    *,
    task_id: str,
    model: str,
    fallback_used: bool,
    elapsed_s: float,
    idle_timeout_s: int,
    timeout_s: int,
    timeout_kind: str,
    last_evt: str,
    tool_trace: list[str],
    prompt_chars: int,
    output_chars: int,
    actual_models: list[str] | None,
    error: str,
    output_log_path: str | None,
    log_path: Path | None = DEFAULT_TIMEOUT_LOG,
) -> str | None:
    """Append one structured timeout incident JSONL record for root-cause aggregation."""
    if log_path is None:
        return None
    record = {
        "ts_kst": datetime.now(KST).isoformat(),
        "task_id": str(task_id or "unknown"),
        "model": str(model or "unknown"),
        "fallback_used": bool(fallback_used),
        "elapsed_s": round(float(elapsed_s), 2),
        "idle_timeout_s": int(idle_timeout_s),
        "timeout_s": int(timeout_s),
        "timeout_kind": str(timeout_kind or "wall"),
        "last_evt": str(last_evt or "unknown"),
        "tool_trace": list(tool_trace or [])[-20:],
        "prompt_chars": int(prompt_chars),
        "output_chars": int(output_chars),
        "actual_models": list(actual_models or []),
        "error": str(error or ""),
        "output_log_path": output_log_path,
    }
    dest = Path(log_path)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    try:
        with _TIMEOUT_LOG_LOCK:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("a", encoding="utf-8") as fp:
                fp.write(line)
        return str(dest)
    except OSError:
        return None
