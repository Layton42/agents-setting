#!/usr/bin/env python3
"""Safe dynamic workflow & batch runner for OpenCode 2 (litellm-free/* only).

Enforces:
- Strict 4-model allowlist (local LiteLLM firewall only)
- Pre-flight OpenRouter quota check (exit 3 on paid usage, 2 on fallback, 1 on error)
- Hard concurrency cap (max 3 parallel workers)
- Closed stdin + live JSON-stream fast-abort on 429 retry loops / 404 data policy
- Automatic free fallback chain (worker-glm -> worker-flint, worker-vision -> worker-vision-lite)
- Optional local verify_cmd pipeline with bounded retries (max 2)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import importlib.util
import inspect
import json
import os
import shutil
import subprocess
import tempfile
import sys
import threading
import time
import re
from pathlib import Path
from typing import Any

# ORCA-GATEWAY-META-PATCH:START
import json as _orca_json
import os as _orca_os
import subprocess as _orca_subprocess
import threading as _orca_threading
from datetime import datetime as _orca_dt, timedelta as _orca_td, timezone as _orca_tz
from pathlib import Path as _orca_Path

_ORCA_TASK_CTX = _orca_threading.local()
_ORCA_AUDIT_LOG_DIR = _orca_Path(r"D:\orca-tools\litellm-free\logs")
_ORCA_OPENCODE_CFG = _orca_Path.home() / ".config" / "opencode" / "opencode.json"
_ORCA_KST = _orca_tz(_orca_td(hours=9))


def _orca_set_task_ctx(task_obj):
    if isinstance(task_obj, dict):
        tid = task_obj.get("id")
        cwd = task_obj.get("cwd") or ""
        _ORCA_TASK_CTX.task_id = str(tid)[:128] if tid else None
        _ORCA_TASK_CTX.worktree = _orca_Path(str(cwd)).name[:128] if cwd else None


def _orca_merge_opencode_headers(env):
    tid = getattr(_ORCA_TASK_CTX, "task_id", None)
    if not tid:
        return env
    wt = getattr(_ORCA_TASK_CTX, "worktree", None) or ""
    new_env = dict(_orca_os.environ if env is None else env)
    overlay = {}
    existing = new_env.get("OPENCODE_CONFIG_CONTENT")
    if existing:
        try:
            parsed = _orca_json.loads(existing)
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

    if _ORCA_OPENCODE_CFG.exists():
        try:
            gcfg = _orca_json.loads(_ORCA_OPENCODE_CFG.read_text(encoding="utf-8"))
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
    new_env["OPENCODE_CONFIG_CONTENT"] = _orca_json.dumps(overlay, ensure_ascii=False)
    return new_env


_ORIG_ORCA_POPEN = _orca_subprocess.Popen


class _OrcaMetaPopen(_ORIG_ORCA_POPEN):
    def __init__(self, args, *pargs, **kwargs):
        try:
            cmd_str = " ".join(str(x) for x in args) if isinstance(args, (list, tuple)) else str(args)
            if "opencode" in cmd_str.lower() and getattr(_ORCA_TASK_CTX, "task_id", None):
                kwargs["env"] = _orca_merge_opencode_headers(kwargs.get("env"))
        except Exception:
            pass
        super().__init__(args, *pargs, **kwargs)


_orca_subprocess.Popen = _OrcaMetaPopen
if "Popen" in globals() and globals()["Popen"] is _ORIG_ORCA_POPEN:
    Popen = _OrcaMetaPopen


def _orca_parse_utc(ts_str):
    if not ts_str:
        return None
    try:
        return _orca_dt.fromisoformat(str(ts_str).replace("Z", "+00:00"))
    except Exception:
        return None


def _orca_refine_payload(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return payload
    for r in payload["results"]:
        if not isinstance(r, dict):
            continue
        tid = r.get("id")
        win = r.get("actual_model_window_utc")
        if not tid or not isinstance(win, list) or len(win) != 2:
            continue
        t0, t1 = _orca_parse_utc(win[0]), _orca_parse_utc(win[1])
        if not t0 or not t1:
            continue
        lo = t0 - _orca_td(seconds=5)
        hi = t1 + _orca_td(seconds=5)
        dates = sorted({
            lo.astimezone(_ORCA_KST).strftime("%Y%m%d"),
            hi.astimezone(_ORCA_KST).strftime("%Y%m%d"),
        })
        matched = []
        for d in dates:
            lp = _ORCA_AUDIT_LOG_DIR / f"actual-models-{d}.jsonl"
            if not lp.exists():
                continue
            try:
                for line in lp.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if not line.strip():
                        continue
                    rec = _orca_json.loads(line)
                    if rec.get("task_id") != tid:
                        continue
                    rt = _orca_parse_utc(rec.get("ts_utc"))
                    if rt and lo <= rt <= hi:
                        matched.append(rec)
            except Exception:
                continue
        if not matched:
            continue

        grouped = {}
        order = []
        actual_models = []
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
# ORCA-GATEWAY-META-PATCH:END

# ORCA-IDLE-TIMEOUT-PATCH:START
_ORCA_DEFAULT_IDLE_TIMEOUT_S = 240
_ORCA_CLI_IDLE_TIMEOUT_S = None


def _orca_set_cli_idle_timeout(val):
    global _ORCA_CLI_IDLE_TIMEOUT_S
    if val is None:
        _ORCA_CLI_IDLE_TIMEOUT_S = None
        return None
    iv = int(val)
    if iv <= 0:
        raise ValueError(f"idle_timeout_s must be > 0, got {val!r}")
    _ORCA_CLI_IDLE_TIMEOUT_S = iv
    return iv


def _orca_capture_cli_args(res):
    ns = res[0] if isinstance(res, tuple) and res else res
    _orca_set_cli_idle_timeout(getattr(ns, "idle_timeout", None))
    return res


def _orca_resolve_idle_timeout_s(task_obj=None, explicit=None):
    raw_val = None
    if isinstance(task_obj, dict) and task_obj.get("idle_timeout_s") is not None:
        raw_val = task_obj.get("idle_timeout_s")
    elif explicit is not None:
        raw_val = explicit
    elif _ORCA_CLI_IDLE_TIMEOUT_S is not None:
        raw_val = _ORCA_CLI_IDLE_TIMEOUT_S
    else:
        raw_val = _ORCA_DEFAULT_IDLE_TIMEOUT_S
    iv = int(raw_val)
    if iv <= 0:
        raise ValueError(f"idle_timeout_s must be > 0, got {raw_val!r}")
    return iv
# ORCA-IDLE-TIMEOUT-PATCH:END



ALLOWED_MODELS = {
    "litellm-free/worker-flint",
    "litellm-free/worker-glm",
    "litellm-free/worker-vision",
    "litellm-free/worker-vision-lite",
    "litellm-free/worker-open",
    "litellm-free/worker-open-vision",
}

ZDR_ONLY_PATHS_FILE = Path(r"D:\orca-tools\zdr-only-paths.txt")

SECRET_PATTERNS = [
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("openai_or_openrouter_key", re.compile(r"\bsk-(?:proj-|or-v1-|ant-api\d+-)?[A-Za-z0-9\-_]{20,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9_-]{20,}\b")),
    ("cerebras_api_key", re.compile(r"\bcsk-[A-Za-z0-9_-]{20,}\b")),
    ("nvidia_nim_api_key", re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}\b")),

]

SENSITIVE_FILENAME_RE = re.compile(
    r"(?:^|[\\/\"'`\s])(?:\.env(?:\.(?!example\b|sample\b|template\b)[A-Za-z0-9_.-]+)?|[^\\/\"'`\s]+\.(?:pem|key|p12|pfx)|id_rsa(?:\.pub)?|id_ed25519(?:\.pub)?|credentials(?:[._-][A-Za-z0-9_-]+)?\.json|secrets?(?:[._-][A-Za-z0-9_-]+)?\.(?:json|ya?ml|toml|env|txt))(?=$|[\s\"'`,;:\)])",
    re.IGNORECASE,
)

TEXT_SCAN_EXTS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".env", ".ps1", ".sh", ".bat", ".cmd",
    ".c", ".cpp", ".h", ".hpp", ".cs", ".java", ".go", ".rs", ".sql", ".xml", ".html", ".css",
}


def load_zdr_only_paths() -> list[Path]:
    raw_items: list[str] = []
    if ZDR_ONLY_PATHS_FILE.exists():
        for line in ZDR_ONLY_PATHS_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                raw_items.append(s)
    env_raw = os.environ.get("OPENCODE_ZDR_ONLY_PATHS", "")
    for item in env_raw.split(";"):
        s = item.strip()
        if s:
            raw_items.append(s)
    resolved: list[Path] = []
    for item in raw_items:
        try:
            resolved.append(Path(item).expanduser().resolve())
        except Exception:
            pass
    return resolved


def _is_under_path(candidate: Path, protected: Path) -> bool:
    try:
        c = candidate.expanduser().resolve()
        return c == protected or protected in c.parents
    except Exception:
        return False


def _scan_text_for_secrets(text: str) -> str | None:
    for label, pat in SECRET_PATTERNS:
        if pat.search(text):
            return label
    return None


def validate_tasks_sensitivity(tasks: list[dict[str, Any]], zdr_only_paths: list[Path] | None = None) -> dict[str, Any] | None:
    protected_paths = load_zdr_only_paths() if zdr_only_paths is None else zdr_only_paths
    default_cwd = Path.cwd()

    for idx, t in enumerate(tasks):
        task_id = str(t.get("id") or f"task_{idx + 1}")
        model = str(t.get("model") or "litellm-free/worker-flint")
        fb = t.get("fallback_model")
        is_open = (model in OPEN_TRACK_MODELS) or (fb in OPEN_TRACK_MODELS)
        prompt = str(t.get("prompt") or "")

        # 1) Prompt secret token & sensitive filename check (ALL tracks)
        hit_secret = _scan_text_for_secrets(prompt)
        if hit_secret:
            return {
                "status": "blocked_sensitive_content",
                "task_id": task_id,
                "reason": f"Secret pattern ({hit_secret}) detected in prompt. Handle directly in agy/claude.",
            }
        m_file = SENSITIVE_FILENAME_RE.search(prompt)
        if m_file:
            return {
                "status": "blocked_sensitive_content",
                "task_id": task_id,
                "reason": f"Sensitive filename ({m_file.group(0).strip()}) referenced in prompt. Handle directly in agy/claude.",
            }

        # Collect attached files & working directory
        raw_files: list[str] = []
        for k in ("files", "file"):
            v = t.get(k)
            if isinstance(v, str) and v:
                raw_files.append(v)
            elif isinstance(v, list):
                raw_files.extend(str(x) for x in v if x)

        cwd_val = t.get("cwd") or t.get("workdir")
        cwd_path = Path(str(cwd_val)) if cwd_val else default_cwd

        # 2) Attached files: filename + text content secret scan (ALL tracks)
        for rf in raw_files:
            if SENSITIVE_FILENAME_RE.search(rf):
                return {
                    "status": "blocked_sensitive_content",
                    "task_id": task_id,
                    "reason": f"Sensitive attached file ({rf}) blocked for all free workers. Handle directly in agy/claude.",
                }
            fp = Path(rf)
            if not fp.is_absolute():
                fp = cwd_path / fp
            if fp.exists() and fp.is_file() and fp.suffix.lower() in TEXT_SCAN_EXTS and fp.stat().st_size <= 512_000:
                content = fp.read_text(encoding="utf-8", errors="ignore")
                file_secret = _scan_text_for_secrets(content)
                if file_secret:
                    return {
                        "status": "blocked_sensitive_content",
                        "task_id": task_id,
                        "reason": f"Secret pattern ({file_secret}) detected inside attached file ({rf}). Handle directly in agy/claude.",
                    }

        # 3) ZDR-only protected path check (OPEN track only)
        if is_open and protected_paths:
            prompt_lower = prompt.lower().replace("/", "\\")
            for p_root in protected_paths:
                p_str = str(p_root).lower().replace("/", "\\")
                if _is_under_path(cwd_path, p_root) or (p_str in prompt_lower):
                    return {
                        "status": "blocked_zdr_only_path",
                        "task_id": task_id,
                        "reason": f"Protected ZDR-only path ({p_root}) cannot use {model}. Use litellm-free/worker-glm or worker-flint.",
                    }
                for rf in raw_files:
                    fp = Path(rf)
                    if not fp.is_absolute():
                        fp = cwd_path / fp
                    if _is_under_path(fp, p_root):
                        return {
                            "status": "blocked_zdr_only_path",
                            "task_id": task_id,
                            "reason": f"Protected ZDR-only file ({rf}) cannot use {model}. Use litellm-free/worker-glm or worker-flint.",
                        }
    return None


OPEN_TRACK_MODELS = {
    "litellm-free/worker-open",
    "litellm-free/worker-open-vision",
}

DEFAULT_FALLBACKS = {
    "litellm-free/worker-glm": "litellm-free/worker-flint",
    "litellm-free/worker-vision": "litellm-free/worker-vision-lite",
    "litellm-free/worker-open": "litellm-free/worker-flint",
    "litellm-free/worker-open-vision": "litellm-free/worker-vision",
}

QUOTA_SCRIPT = r"D:\orca-tools\check-openrouter-quota.ps1"
HARD_MAX_PARALLEL = 3
HARD_MAX_VERIFY_RETRIES = 2

A2A_COMPACT_PREFIX = (
    "[A2A-COMPACT] Reason and use tools normally; format ONLY your final reply in English ASCII (<=5 lines, no prose or code fences; keep verbatim non-ASCII paths/errors if any):\n"
    "ST:<OK|FAIL|BLOCKED|NEED_DECISION|NEED_CTX> | T:<task_id> | REF:<branch@sha or cwd>\n"
    "CHG:<path:L1-L2(brief delta); ... or none>\n"
    "TST:<exact cmd=pass/total or not-run(reason)> | ERR:<1-2 lines @ log_path or [item :: why] or none>\n"
    "ART:<path or none> | NEXT:<merge|retry|review|ask>\n"
    "Never fabricate missing context (use ST:NEED_CTX) or omit failing test commands/errors.\n\n"
)
A2A_KNOWN_KEYS = ("ST", "T", "REF", "CHG", "TST", "ERR", "ART", "NEXT")
A2A_REQUIRED_KEYS = ("ST", "T", "CHG", "TST", "ERR", "NEXT")
A2A_VALID_STATUSES = {"OK", "FAIL", "BLOCKED", "NEED_DECISION", "NEED_CTX"}
A2A_HALT_STATUSES = {"NEED_CTX", "NEED_DECISION", "BLOCKED"}
_A2A_KEY_RE = re.compile(r"(?:^|\|)\s*(ST|T|REF|CHG|TST|ERR|ART|NEXT)\s*:")


def _accumulate_tokens(acc: dict[str, Any], delta: dict[str, Any]) -> None:
    for k, v in delta.items():
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            prev = acc.get(k, 0)
            acc[k] = prev + v if isinstance(prev, (int, float)) else v
        elif isinstance(v, dict):
            sub = acc.get(k)
            if not isinstance(sub, dict):
                sub = {}
                acc[k] = sub
            _accumulate_tokens(sub, v)


def parse_a2a_compact(output: str) -> dict[str, Any]:
    raw = (output or "").strip()
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1] == "```":
        lines = lines[1:-1]

    fields: dict[str, str] = {}
    for ln in lines:
        matches = list(_A2A_KEY_RE.finditer(ln))
        if not matches:
            continue
        for idx, m in enumerate(matches):
            key = m.group(1)
            val_start = m.end()
            val_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(ln)
            val = ln[val_start:val_end].strip()
            if val:
                fields[key] = val

    missing: list[str] = []
    for req in A2A_REQUIRED_KEYS:
        val = fields.get(req, "")
        if not val:
            missing.append(req)
    st_val = fields.get("ST")
    if st_val:
        norm_st = st_val.upper()
        if norm_st in A2A_VALID_STATUSES:
            fields["ST"] = norm_st
        else:
            missing.append("ST(invalid)")

    return {
        "compact_ok": len(missing) == 0,
        "compact_missing": missing,
        "compact_fields": fields,
        "compact_lines": len(lines),
        "output_chars": len(raw),
    }


def _attach_telemetry(
    result: dict[str, Any],
    tokens: dict[str, Any],
    compact_enabled: bool,
    artifact_dir: Path | None = None,
    max_inline_output: int = 800,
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


def kill_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def check_quota(threshold: int) -> tuple[int, dict[str, Any]]:
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        QUOTA_SCRIPT,
        "-Threshold",
        str(threshold),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    raw = (res.stdout or "").strip()
    data: dict[str, Any] = {}
    if raw:
        try:
            data = json.loads(raw.splitlines()[-1])
        except json.JSONDecodeError:
            data = {"raw_stdout": raw}
    if res.stderr.strip():
        data["stderr"] = res.stderr.strip()

    usage = data.get("key_usage_usd")
    if res.returncode == 3 or (isinstance(usage, (int, float)) and usage > 0):
        return 3, data
    if res.returncode == 2:
        return 2, data
    if res.returncode != 0:
        return 1, data
    return 0, data


def resolve_opencode_bin() -> str:
    for name in ("opencode2.exe", "opencode.exe", "opencode2.cmd", "opencode2", "opencode.cmd", "opencode"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError("opencode2 CLI not found in PATH")


def run_opencode_once(
    opencode_bin: str,
    model: str,
    prompt: str,
    cwd: str,
    files: list[str],
    timeout_s: int,
    max_429_retries: int,
    idle_timeout_s: int | None = None,
) -> dict[str, Any]:
    idle_timeout_s = _orca_resolve_idle_timeout_s(explicit=idle_timeout_s)
    use_stdin = len(prompt) > 1500 or "\n" in prompt
    prompt_fp = None
    if use_stdin:
        prompt_fp = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
        prompt_fp.write(prompt.encode("utf-8", "surrogateescape").decode("utf-8", "replace"))
        prompt_fp.flush()
        prompt_fp.seek(0)

    cmd = [opencode_bin, "run", "--auto", "-m", model, "--archived", "--format", "json"]
    for f in files:
        cmd.extend(["-f", f])
    if not use_stdin:
        cmd.append(prompt)

    start = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdin=prompt_fp if prompt_fp is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    text_parts: list[str] = []
    stderr_lines: list[str] = []
    tool_trace: list[str] = []
    abort_reason: str | None = None
    abort_detail: str | None = None
    rate_limit_hits = 0
    cost = 0.0
    tokens: dict[str, Any] = {}
    last_activity = start
    last_event_type = "start"
    last_error_msg = ""

    def read_stderr() -> None:
        nonlocal last_activity
        assert proc.stderr is not None
        for line in proc.stderr:
            last_activity = time.monotonic()
            stderr_lines.append(line.rstrip())

    def read_stdout() -> None:
        nonlocal abort_reason, abort_detail, rate_limit_hits, cost, tokens, last_activity, last_event_type, last_error_msg
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            last_activity = time.monotonic()
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue

            etype = evt.get("type")
            last_event_type = str(etype or "unknown")
            if etype == "text":
                part = evt.get("part") or {}
                txt = part.get("text")
                if isinstance(txt, str):
                    text_parts.append(txt)
            elif etype in ("tool_use", "tool_call", "tool_result") or (
                isinstance(evt.get("part"), dict) and evt["part"].get("type") == "tool"
            ):
                part = evt.get("part") if isinstance(evt.get("part"), dict) else {}
                tname = str(part.get("tool") or part.get("name") or evt.get("tool") or etype or "tool")
                state = part.get("state") if isinstance(part.get("state"), dict) else {}
                tstate = str(state.get("status") or part.get("status") or "")
                rel_s = int(time.monotonic() - start)
                tool_trace.append(f"+{rel_s}s {tname}" + (f"({tstate})" if tstate else ""))
                if len(tool_trace) > 20:
                    del tool_trace[:-20]
            elif etype == "step_finish":
                part = evt.get("part") or {}
                if isinstance(part.get("cost"), (int, float)):
                    cost += float(part["cost"])
                if isinstance(part.get("tokens"), dict):
                    _accumulate_tokens(tokens, part["tokens"])
            elif etype in ("retry", "error"):
                err = evt.get("error") or {}
                msg = str(err.get("message") or evt.get("message") or "")
                status = err.get("status")
                low = msg.lower()
                if msg:
                    last_error_msg = msg[:300]
                if status == 404 or "data policy" in low:
                    abort_reason = "data_policy_404"
                    abort_detail = msg[:300]
                    kill_process_tree(proc)
                    return
                if status == 429 or "rate-limit" in low or "rate_limit" in low or "429" in low:
                    rate_limit_hits += 1
                    if rate_limit_hits >= max_429_retries:
                        abort_reason = "rate_limited_429"
                        abort_detail = msg[:300]
                        kill_process_tree(proc)
                        return
                if etype == "error" and (status in (500, 502, 503, 504) or "timeout" in low or "timed out" in low):
                    abort_reason = "timeout"
                    abort_detail = f"provider error ({status}): {msg[:240]}"
                    kill_process_tree(proc)
                    return

    t_out = threading.Thread(target=read_stdout, daemon=True)
    t_err = threading.Thread(target=read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    while proc.poll() is None:
        now = time.monotonic()
        if now - start >= timeout_s:
            abort_reason = "timeout"
            extra = last_error_msg or (" | ".join(stderr_lines[-2:]) if stderr_lines else "")
            abort_detail = f"exceeded {timeout_s}s (last_evt={last_event_type}, idle={int(now - last_activity)}s)" + (f" :: {extra[:200]}" if extra else "")
            kill_process_tree(proc)
            break
        if idle_timeout_s > 0 and (now - last_activity) >= idle_timeout_s:
            abort_reason = "timeout"
            extra = last_error_msg or (" | ".join(stderr_lines[-2:]) if stderr_lines else "")
            abort_detail = f"idle {idle_timeout_s}s without events (last_evt={last_event_type})" + (f" :: {extra[:200]}" if extra else "")
            kill_process_tree(proc)
            break
        time.sleep(0.5)

    t_out.join(timeout=3)
    t_err.join(timeout=3)
    if prompt_fp is not None:
        prompt_fp.close()
    elapsed = round(time.monotonic() - start, 2)

    if abort_reason:
        return {
            "ok": False,
            "reason": abort_reason,
            "error": abort_detail or abort_reason,
            "output": "\n".join(text_parts).strip(),
            "elapsed_s": elapsed,
            "cost": cost,
            "tokens": tokens,
            "tool_trace": tool_trace,
        }

    if proc.returncode != 0:
        err_msg = "\n".join(stderr_lines[-5:]).strip() or f"exit code {proc.returncode}"
        return {
            "ok": False,
            "reason": "process_error",
            "error": err_msg,
            "output": "\n".join(text_parts).strip(),
            "elapsed_s": elapsed,
            "cost": cost,
            "tokens": tokens,
            "tool_trace": tool_trace,
        }

    return {
        "ok": True,
        "reason": "ok",
        "error": None,
        "output": "\n".join(text_parts).strip(),
        "elapsed_s": elapsed,
        "cost": cost,
        "tokens": tokens,
    }


def _git_dirty_paths(cwd: str) -> set[str]:
    res = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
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
        out.add(raw.strip('"').replace("\\", "/").lstrip("./").rstrip("/"))
    return out


_CHG_LINE_SUFFIX_RE = re.compile(r":(?:L\d+(?:-L?\d+)?|\d+(?:-\d+)?)$")


def _parse_chg_paths(chg_value: str) -> list[str]:
    """Parse an A2A CHG field into normalized file paths (ignoring (...) annotations)."""
    raw = (chg_value or "").strip()
    if not raw or raw.lower() in ("none", "n/a", "-"):
        return []
    # Strip text inside parentheses (e.g. "mod.py:L1-L2(updated)").
    cleaned: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in raw:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            buf.append(ch)
    cleaned.append("".join(buf))
    entries: list[str] = []
    for part in ";".join(cleaned).split(";"):
        entry = part.strip()
        if not entry:
            continue
        entry = _CHG_LINE_SUFFIX_RE.sub("", entry)
        entry = entry.replace("\\", "/")
        while entry.startswith("./"):
            entry = entry[2:]
        entry = entry.rstrip("/")
        if entry:
            entries.append(entry)
    return entries


def _check_chg_mismatch(chg_value: str, changed_files: list[str]) -> dict[str, Any] | None:
    """Compare reported CHG paths vs actual git changed_files. None if they match."""
    reported = _parse_chg_paths(chg_value)
    actual = [
        str(f).replace("\\", "/").lstrip("./").rstrip("/") for f in (changed_files or [])
    ]

    def norm(p: str) -> str:
        return p.rstrip("/")

    actual_set = {norm(a) for a in actual}
    reported_norm = [norm(r) for r in reported]

    matched_actual: set[str] = set()
    unverified: list[str] = []
    for r in reported_norm:
        if r in actual_set:
            matched_actual.add(r)
            continue
        # Unambiguous suffix match when reported is a basename/subpath of an actual file.
        candidates = {a for a in actual_set if a.endswith("/" + r) or a == r}
        if len(candidates) == 1:
            matched_actual.add(next(iter(candidates)))
        else:
            unverified.append(r)

    unreported = sorted(actual_set - matched_actual)
    if not unreported and not unverified:
        # Every reported path maps to an actual changed file and vice versa.
        return None
    return {
        "reported": sorted(set(reported_norm)),
        "actual": sorted(actual_set),
        "unreported": unreported,
        "unverified": unverified,
    }


def _out_of_scope_paths(changed: set[str], allowed: list[str]) -> list[str]:
    norm_allowed = [a.strip().replace("\\", "/").lstrip("./").rstrip("/") for a in allowed if a.strip()]
    bad = []
    for ch in sorted(changed):
        if not any(ch == a or ch.startswith(a + "/") for a in norm_allowed):
            bad.append(ch)
    return bad


DEFAULT_ARTIFACT_DIR = Path(r"D:\orca-tools\litellm-free\logs\batch-outputs")
DEFAULT_MAX_INLINE_OUTPUT = 800
_ARTIFACT_SEQ_LOCK = threading.Lock()
_ARTIFACT_SEQ = 0

_VERIFY_SIGNAL_RE = re.compile(
    r"(?:^|\b)(?:FAILED|FAIL:|ERROR:|ERROR\b|Traceback\b|AssertionError|SyntaxError|TypeError|"
    r"ValueError|ImportError|ModuleNotFoundError|AttributeError|KeyError|NameError|RuntimeError|"
    r"error\s+TS\d+|error\[E\d+\]|short test summary info)|"
    r"^\s*E\s+|"
    r'File ".*", line \d+|'
    r":\d+(?::\d+)?:?\s*(?:error|failed)\b",
    re.IGNORECASE,
)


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
    now = _orca_dt.now(_ORCA_KST)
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


def summarize_verify_failure(raw: str, max_chars: int = 1500) -> str:
    text = (raw or "").strip()
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    selected: set[int] = set()
    for idx, ln in enumerate(lines):
        if _VERIFY_SIGNAL_RE.search(ln):
            for near in (idx - 1, idx, idx + 1):
                if 0 <= near < len(lines):
                    selected.add(near)

    non_empty_indices = [i for i, ln in enumerate(lines) if ln.strip()]
    tail_indices = set(non_empty_indices[-8:])

    if not selected:
        return text[-max_chars:]

    keep = sorted(selected | tail_indices)
    rendered_parts: list[str] = []
    prev = -1
    for idx in keep:
        if prev != -1 and idx > prev + 1:
            rendered_parts.append("...")
        rendered_parts.append(lines[idx])
        prev = idx

    condensed = "\n".join(rendered_parts).strip()
    if len(condensed) <= max_chars:
        return condensed
    marker = "\n...[truncated]...\n"
    if max_chars <= len(marker) + 20:
        return condensed[-max_chars:]
    budget = max_chars - len(marker)
    head_len = int(budget * 0.6)
    tail_len = budget - head_len
    return condensed[:head_len].rstrip() + marker + condensed[-tail_len:].lstrip()


def run_verify_detailed(
    verify_cmd: str,
    cwd: str,
    timeout_s: int,
    max_chars: int = 1500,
) -> tuple[bool, str, str]:
    res = subprocess.run(
        verify_cmd,
        cwd=cwd,
        shell=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    raw = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
    ok = res.returncode == 0
    summary = raw[-max_chars:] if ok and len(raw) > max_chars else (raw if ok else summarize_verify_failure(raw, max_chars=max_chars))
    return ok, summary, raw


def run_verify(verify_cmd: str, cwd: str, timeout_s: int) -> tuple[bool, str]:
    ok, summary, _raw = run_verify_detailed(verify_cmd, cwd=cwd, timeout_s=timeout_s)
    return ok, summary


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
        "files": [str(x) for x in (task.get("files") or [])],
        "compact_enabled": bool(compact_enabled),
        "context_pack": task.get("context_pack"),
        "git_head": _git_head_sha(cwd),
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def compute_paths_state_hash(cwd: str, paths: list[str]) -> str:
    root = Path(cwd)
    h = hashlib.sha256()
    normed = sorted({
        str(p).strip().replace("\\", "/").lstrip("./").rstrip("/")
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
            "updated_at": _orca_dt.now(_ORCA_KST).isoformat(),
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
) -> tuple[str | None, str | None]:
    targets = [str(x) for x in (cfg.get("targets") or []) if str(x).strip()]
    brain_refs = [str(x) for x in (cfg.get("brain_refs") or []) if str(x).strip()]
    lessons_paths = [str(x) for x in (cfg.get("lessons_paths") or []) if str(x).strip()]
    include_lessons = bool(cfg.get("include_lessons", False))

    # Sensitive filename check on requested paths (paths only, never prose bodies).
    for p in [*targets, *lessons_paths]:
        if SENSITIVE_FILENAME_RE.search(p):
            return None, f"sensitive filename blocked in context_pack request: {p}"

    if not targets and not brain_refs and not lessons_paths and not include_lessons:
        return None, None

    packer_path = Path(__file__).resolve().parent / "pack-context.py"
    if not packer_path.is_file():
        return None, f"pack-context.py not found at {packer_path}"
    try:
        spec = importlib.util.spec_from_file_location("_orca_pack_context", packer_path)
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
        # Safe forward/backward compatibility: only pass kwargs the installed
        # pack-context.py actually supports.
        try:
            supported = set(inspect.signature(mod.build_context_pack).parameters)
            if any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in inspect.signature(mod.build_context_pack).parameters.values()
            ):
                supported = set(candidate_kwargs)
        except (TypeError, ValueError):
            supported = set(candidate_kwargs)
        kwargs = {k: v for k, v in candidate_kwargs.items() if k in supported}
        pack = mod.build_context_pack(**kwargs)
        return str(pack.get("rendered_text") or "").strip() or None, None
    except Exception as exc:
        return None, f"context_pack failed: {exc}"


def execute_task(
    opencode_bin: str,
    task: dict[str, Any],
    default_timeout: int,
    max_429_retries: int,
    allow_fallback: bool,
    compact: bool = True,
    artifact_dir: Path | None = DEFAULT_ARTIFACT_DIR,
    max_inline_output: int = DEFAULT_MAX_INLINE_OUTPUT,
) -> dict[str, Any]:
    _orca_set_task_ctx(task)  # ORCA-META-HOOK
    task_id = str(task.get("id") or task.get("name") or "task")
    model = str(task.get("model") or "litellm-free/worker-flint")
    prompt = str(task.get("prompt") or "").strip()
    cwd = str(task.get("cwd") or os.getcwd())
    files = [str(f) for f in (task.get("files") or [])]
    allowed_paths = [str(x) for x in (task.get("allowed_paths") or [])]
    timeout_s = int(task.get("timeout_s") or default_timeout)
    verify_cmd = task.get("verify_cmd")
    max_retries = min(max(0, int(task.get("max_retries", 1 if verify_cmd else 0))), HARD_MAX_VERIFY_RETRIES)
    compact_enabled = compact if task.get("compact") is None else bool(task.get("compact"))

    fallback_model = task.get("fallback_model")
    if fallback_model is None and allow_fallback:
        fallback_model = DEFAULT_FALLBACKS.get(model)

    if model not in ALLOWED_MODELS:
        return {"id": task_id, "status": "rejected", "error": f"Disallowed model: {model}"}
    if fallback_model and fallback_model not in ALLOWED_MODELS:
        return {"id": task_id, "status": "rejected", "error": f"Disallowed fallback_model: {fallback_model}"}
    if not prompt:
        return {"id": task_id, "status": "rejected", "error": "Empty prompt"}

    current_model = model
    fallback_used = False
    context_pack_error: str | None = None
    is_open_track = (model in OPEN_TRACK_MODELS) or (str(fallback_model or "") in OPEN_TRACK_MODELS)
    prefix_parts: list[str] = []
    if compact_enabled and "[A2A-COMPACT]" not in prompt:
        prefix_parts.append(A2A_COMPACT_PREFIX)
    if allowed_paths:
        env_tail = (
            " Environment: Windows 11, PowerShell 7 (use native Windows paths directly; do NOT probe Linux paths)."
            if os.name == "nt"
            else ""
        )
        prefix_parts.append(
            "[SCOPE] Modify ONLY: " + ", ".join(allowed_paths)
            + ". Do NOT create new crates/files outside this list. "
            "Start editing within 3 tool calls; do not scan unrelated directories."
            + env_tail
            + "\n\n"
        )
    elif os.name == "nt" and "[ENV]" not in prompt:
        prefix_parts.append(
            "[ENV] Windows 11, PowerShell 7 (use native Windows paths directly; do NOT probe Linux paths).\n\n"
        )
    if compact_enabled and f"T:{task_id}" not in prompt and f"[TASK_ID] {task_id}" not in prompt:
        prefix_parts.append(f"[TASK_ID] {task_id}\n\n")
    if isinstance(task.get("context_pack"), dict):
        packed_text, cp_err = _build_opt_in_context_pack(
            cwd, task["context_pack"], allowed_paths=allowed_paths, is_open_track=is_open_track
        )
        # Post-pack DLP gate (fail-closed): scan packed text for secrets and block on
        # sensitive filename requests BEFORE any worker invocation. Do NOT run
        # SENSITIVE_FILENAME_RE on packed_text prose body (rule text may mention
        # dotenv filenames); only _scan_text_for_secrets for token patterns here.
        if packed_text is not None:
            hit_secret = _scan_text_for_secrets(packed_text)
            if hit_secret:
                return {
                    "id": task_id,
                    "status": "blocked_sensitive_content",
                    "model_used": current_model,
                    "fallback_used": fallback_used,
                    "attempts": 0,
                    "elapsed_s": 0.0,
                    "verify_ok": None,
                    "output": "",
                    "cost": 0.0,
                    "error": f"Secret pattern ({hit_secret}) detected in context pack. Handle directly in agy/claude.",
                    "context_pack_error": cp_err,
                }
        if cp_err and cp_err.lower().startswith("sensitive filename"):
            return {
                "id": task_id,
                "status": "blocked_sensitive_content",
                "model_used": current_model,
                "fallback_used": fallback_used,
                "attempts": 0,
                "elapsed_s": 0.0,
                "verify_ok": None,
                "output": "",
                "cost": 0.0,
                "error": cp_err,
                "context_pack_error": cp_err,
            }
        if packed_text:
            prefix_parts.append(f"[CONTEXT_PACK]\n{packed_text}\n\n")
        elif cp_err:
            context_pack_error = cp_err
    if prefix_parts:
        prompt = "".join(prefix_parts) + prompt
    before_dirty = _git_dirty_paths(cwd)
    active_prompt = prompt
    attempts = 0
    total_elapsed = 0.0
    total_cost = 0.0
    total_tokens: dict[str, Any] = {}
    last_res: dict[str, Any] = {}
    verify_ok: bool | None = None
    verify_output: str | None = None
    verify_log_path: str | None = None
    last_chg_mismatch: dict[str, Any] | None = None
    chg_correction_used = 0
    effective_max_retries = max_retries

    while attempts <= effective_max_retries:
        attempts += 1
        res = run_opencode_once(
            opencode_bin=opencode_bin,
            model=current_model,
            prompt=active_prompt,
            cwd=cwd,
            files=files,
            timeout_s=timeout_s,
            max_429_retries=max_429_retries,
        idle_timeout_s=_orca_resolve_idle_timeout_s(task))
        total_elapsed = round(total_elapsed + res["elapsed_s"], 2)
        total_cost += float(res.get("cost") or 0.0)
        if isinstance(res.get("tokens"), dict):
            _accumulate_tokens(total_tokens, res["tokens"])
        last_res = res

        changed_files = sorted(_git_dirty_paths(cwd) - before_dirty)

        if not res["ok"]:
            if res["reason"] in ("rate_limited_429", "timeout") and fallback_model and not fallback_used:
                current_model = fallback_model
                fallback_used = True
                # Retry the same attempt on the fallback model without burning verify retries
                attempts -= 1
                continue
            status = "fallback_required" if res["reason"] in ("rate_limited_429", "data_policy_404") else "failed"
            payload: dict[str, Any] = {
                "id": task_id,
                "status": status,
                "model_used": current_model,
                "fallback_used": fallback_used,
                "attempts": attempts,
                "elapsed_s": total_elapsed,
                "verify_ok": verify_ok,
                "output": res["output"],
                "cost": total_cost,
                "error": res["error"],
            }
            if res.get("tool_trace"):
                payload["tool_trace"] = list(res["tool_trace"])
            if context_pack_error:
                payload["context_pack_error"] = context_pack_error
            return _attach_telemetry(
                payload,
                total_tokens,
                compact_enabled,
                artifact_dir=artifact_dir,
                max_inline_output=max_inline_output,
                changed_files=changed_files,
            )

        if allowed_paths:
            bad_paths = _out_of_scope_paths(set(changed_files), allowed_paths)
            if bad_paths:
                payload = {
                    "id": task_id,
                    "status": "scope_violation",
                    "model": current_model,
                    "attempts": attempts,
                    "elapsed_s": total_elapsed,
                    "out_of_scope": bad_paths,
                    "output": res["output"],
                    "cost": total_cost,
                    "error": f"Modified/created files outside allowed_paths: {', '.join(bad_paths)}",
                }
                if context_pack_error:
                    payload["context_pack_error"] = context_pack_error
                return _attach_telemetry(
                    payload,
                    total_tokens,
                    compact_enabled,
                    artifact_dir=artifact_dir,
                    max_inline_output=max_inline_output,
                    changed_files=changed_files,
                )
        if compact_enabled:
            compact_st = parse_a2a_compact(res["output"]).get("compact_fields", {}).get("ST")
            if compact_st in A2A_HALT_STATUSES:
                payload = {
                    "id": task_id,
                    "status": compact_st.lower(),
                    "model_used": current_model,
                    "fallback_used": fallback_used,
                    "attempts": attempts,
                    "elapsed_s": total_elapsed,
                    "verify_ok": verify_ok,
                    "output": res["output"],
                    "cost": total_cost,
                    "error": f"Worker halted with ST:{compact_st}",
                }
                if context_pack_error:
                    payload["context_pack_error"] = context_pack_error
                return _attach_telemetry(
                    payload,
                    total_tokens,
                    compact_enabled,
                    artifact_dir=artifact_dir,
                    max_inline_output=max_inline_output,
                    changed_files=changed_files,
                )
        # Wave 2: code-level CHG vs actual git diff verification gate.
        if compact_enabled:
            _chg_fields = parse_a2a_compact(res["output"]).get("compact_fields", {})
            if _chg_fields.get("ST") == "OK" and _git_head_sha(cwd) != "NO_GIT":
                chg_mismatch = _check_chg_mismatch(_chg_fields.get("CHG", ""), changed_files)
                last_chg_mismatch = chg_mismatch
                strict = bool(task.get("strict_chg_verify"))
                if chg_mismatch is not None:
                    correction_allowed = attempts <= effective_max_retries or (strict and chg_correction_used < 1)
                    if correction_allowed:
                        if attempts > effective_max_retries:
                            effective_max_retries = attempts
                        chg_correction_used += 1
                        active_prompt = (
                            f"{prompt}\n\nCHG mismatch vs actual git diff:\n"
                            f"reported={chg_mismatch['reported']} actual={chg_mismatch['actual']}\n"
                            f"unreported={chg_mismatch['unreported']} unverified={chg_mismatch['unverified']}\n\n"
                            "Update the code so the CHG field matches the actual git diff, or report CHG:none "
                            "if no files changed. Re-emit the full A2A-COMPACT reply."
                        )
                        continue
                    if strict:
                        payload = {
                            "id": task_id,
                            "status": "chg_mismatch",
                            "model_used": current_model,
                            "fallback_used": fallback_used,
                            "attempts": attempts,
                            "elapsed_s": total_elapsed,
                            "verify_ok": verify_ok,
                            "output": res["output"],
                            "cost": total_cost,
                            "chg_mismatch": chg_mismatch,
                            "error": "Reported CHG does not match actual git diff (strict_chg_verify).",
                        }
                        if context_pack_error:
                            payload["context_pack_error"] = context_pack_error
                        return _attach_telemetry(
                            payload,
                            total_tokens,
                            compact_enabled,
                            artifact_dir=artifact_dir,
                            max_inline_output=max_inline_output,
                            changed_files=changed_files,
                        )
                    # Default backward-compatible mode: keep status='ok', attach field at end.
        if verify_cmd:
            verify_ok, verify_output, raw_verify = run_verify_detailed(
                str(verify_cmd), cwd=cwd, timeout_s=timeout_s
            )
            if verify_ok:
                break
            verify_log_path = _write_artifact_log(
                artifact_dir, task_id, f"-attempt{attempts}-verify", raw_verify
            )
            if attempts <= max_retries:
                active_prompt = (
                    f"{prompt}\n\nPrevious attempt failed verification (`{verify_cmd}`):\n"
                    f"{verify_output}\n\nFix the failure and verify."
                )
                continue
            payload = {
                "id": task_id,
                "status": "fallback_required",
                "model_used": current_model,
                "fallback_used": fallback_used,
                "attempts": attempts,
                "elapsed_s": total_elapsed,
                "verify_ok": False,
                "verify_output": verify_output,
                "output": res["output"],
                "cost": total_cost,
                "error": f"Verification failed after {attempts} attempts",
            }
            if verify_log_path:
                payload["verify_log_path"] = verify_log_path
            if context_pack_error:
                payload["context_pack_error"] = context_pack_error
            return _attach_telemetry(
                payload,
                total_tokens,
                compact_enabled,
                artifact_dir=artifact_dir,
                max_inline_output=max_inline_output,
                changed_files=changed_files,
            )
        break

    final_changed = sorted(_git_dirty_paths(cwd) - before_dirty)
    # Strict CHG verification unresolved after the correction retry -> fail closed.
    if task.get("strict_chg_verify") and last_chg_mismatch is not None:
        payload = {
            "id": task_id,
            "status": "chg_mismatch",
            "model_used": current_model,
            "fallback_used": fallback_used,
            "attempts": attempts,
            "elapsed_s": total_elapsed,
            "verify_ok": verify_ok,
            "output": last_res.get("output", ""),
            "cost": total_cost,
            "chg_mismatch": last_chg_mismatch,
            "error": "Reported CHG does not match actual git diff (strict_chg_verify).",
        }
        if context_pack_error:
            payload["context_pack_error"] = context_pack_error
        return _attach_telemetry(
            payload,
            total_tokens,
            compact_enabled,
            artifact_dir=artifact_dir,
            max_inline_output=max_inline_output,
            changed_files=final_changed,
        )
    payload = {
        "id": task_id,
        "status": "ok",
        "model_used": current_model,
        "fallback_used": fallback_used,
        "attempts": attempts,
        "elapsed_s": total_elapsed,
        "verify_ok": verify_ok,
        "output": last_res.get("output", ""),
        "cost": total_cost,
    }
    if context_pack_error:
        payload["context_pack_error"] = context_pack_error
    if last_chg_mismatch is not None:
        payload["chg_mismatch"] = last_chg_mismatch
    return _attach_telemetry(
        payload,
        total_tokens,
        compact_enabled,
        artifact_dir=artifact_dir,
        max_inline_output=max_inline_output,
        changed_files=final_changed,
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Safe batch/workflow runner for OpenCode 2 (litellm-free/* only)")
    p.add_argument("--tasks", help="Path to JSON file (or '-' for stdin) with a list of task objects")
    p.add_argument("--model", default="litellm-free/worker-flint", help="Single-task model (litellm-free/*)")
    p.add_argument("--fallback", default=None, help="Override fallback model for single-task mode")
    p.add_argument("--no-fallback", action="store_true", help="Disable automatic fallback on 429/timeout")
    p.add_argument("--no-compact", action="store_true", help="Disable A2A-COMPACT prompt wrapper and report validation")
    p.add_argument("--prompt", help="Single-task prompt")
    p.add_argument("--file", action="append", default=[], help="Attach file/image in single-task mode (repeatable)")
    p.add_argument("--cwd", default=os.getcwd(), help="Working directory for single-task mode")
    p.add_argument("--verify-cmd", default=None, help="Optional verification shell command in single-task mode")
    p.add_argument("--max-parallel", type=int, default=3, help="Max concurrent workers (hard-capped at 3)")
    p.add_argument("--timeout", type=int, default=300, help="Per-attempt timeout in seconds (default: 300)")
    p.add_argument("--idle-timeout", type=int, default=None, help="Idle timeout in seconds when no events arrive (default: 240)")  # ORCA-IDLE-HOOK
    p.add_argument("--max-429-retries", type=int, default=2, help="Abort after N 429 retry events (default: 2)")
    p.add_argument("--threshold", type=int, default=50, help="OpenRouter daily quota threshold (default: 50)")
    p.add_argument(
        "--artifact-dir",
        default=str(DEFAULT_ARTIFACT_DIR),
        help="Directory for offloaded raw worker/verify logs (default: batch-outputs under litellm-free/logs)",
    )
    p.add_argument(
        "--max-inline-output",
        type=int,
        default=DEFAULT_MAX_INLINE_OUTPUT,
        help="Max characters kept inline in result JSON output (default: 800; 0 disables truncation)",
    )
    p.add_argument(
        "--resume",
        action="store_true",
        help="Skip previously succeeded tasks whose input and post-run file hashes still match",
    )
    p.add_argument(
        "--state-file",
        default=None,
        help="Checkpoint state JSON path for --resume (defaults to <tasks>.state.json when --tasks is a file)",
    )
    return _orca_capture_cli_args(p.parse_args())


def main() -> int:
    args = parse_args()

    tasks: list[dict[str, Any]]
    if args.tasks:
        raw = sys.stdin.read() if args.tasks == "-" else Path(args.tasks).read_text(encoding="utf-8")
        loaded = json.loads(raw)
        if not isinstance(loaded, list) or not loaded:
            print(json.dumps(_orca_refine_payload({"status": "error", "error": "--tasks must be a non-empty JSON array"})))
            return 1
        tasks = loaded
    elif args.prompt:
        tasks = [
            {
                "id": "single",
                "model": args.model,
                "fallback_model": args.fallback,
                "prompt": args.prompt,
                "cwd": args.cwd,
                "files": args.file,
                "verify_cmd": args.verify_cmd,
            }
        ]
    else:
        print(json.dumps(_orca_refine_payload({"status": "error", "error": "Provide either --tasks or --prompt"})))
        return 1

    # Validate all models upfront before spending any quota call
    for t in tasks:
        m = str(t.get("model") or "litellm-free/worker-flint")
        fb = t.get("fallback_model")
        if m not in ALLOWED_MODELS:
            print(json.dumps(_orca_refine_payload({"status": "error", "error": f"Disallowed model: {m}", "allowed": sorted(ALLOWED_MODELS)})))
            return 1
        if fb is not None and fb not in ALLOWED_MODELS:
            print(json.dumps(_orca_refine_payload({"status": "error", "error": f"Disallowed fallback_model: {fb}", "allowed": sorted(ALLOWED_MODELS)})))
            return 1

    dlp_block = validate_tasks_sensitivity(tasks)
    if dlp_block is not None:
        print(json.dumps(_orca_refine_payload(dlp_block), ensure_ascii=False))
        return 1

    allow_fallback = not args.no_fallback
    compact_default = not args.no_compact
    artifact_dir = Path(args.artifact_dir) if args.artifact_dir else None
    max_inline_output = int(args.max_inline_output)

    state_path: Path | None = None
    explicit_state_file = bool(args.state_file)
    if args.state_file:
        state_path = Path(args.state_file)
    elif args.tasks and args.tasks != "-":
        state_path = Path(f"{args.tasks}.state.json")
    checkpoint_store = BatchCheckpointStore(state_path) if state_path is not None else None

    results: list[dict[str, Any]] = [{}] * len(tasks)
    pending_indices: list[int] = []
    for idx, task in enumerate(tasks):
        task_compact = compact_default if task.get("compact") is None else bool(task.get("compact"))
        if args.resume and checkpoint_store is not None:
            cached = checkpoint_store.try_resume(task, task_compact)
            if cached is not None:
                results[idx] = cached
                continue
        pending_indices.append(idx)

    quota_data: dict[str, Any] = {}
    max_workers = 0
    if pending_indices:
        pending_tasks = [tasks[i] for i in pending_indices]
        all_open_track = all(
            (str(t.get("model") or "litellm-free/worker-flint") in OPEN_TRACK_MODELS)
            and (t.get("fallback_model") is None or t.get("fallback_model") in OPEN_TRACK_MODELS)
            for t in pending_tasks
        )

        quota_code, quota_data = check_quota(args.threshold)
        if quota_code == 2 and all_open_track:
            quota_data["or_exhausted_bypassed"] = True
        elif quota_code != 0:
            status_map = {3: "paid_usage_detected", 2: "fallback_required", 1: "quota_error"}
            print(json.dumps(_orca_refine_payload({"status": status_map.get(quota_code, "quota_error"), "quota": quota_data}), ensure_ascii=False))
            return quota_code

        opencode_bin = resolve_opencode_bin()
        max_workers = min(max(1, args.max_parallel), HARD_MAX_PARALLEL, len(pending_indices))

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {
                pool.submit(
                    execute_task,
                    opencode_bin,
                    tasks[idx],
                    args.timeout,
                    args.max_429_retries,
                    allow_fallback,
                    compact_default,
                    artifact_dir,
                    max_inline_output,
                ): idx
                for idx in pending_indices
            }
            for fut in concurrent.futures.as_completed(future_map):
                idx = future_map[fut]
                res = fut.result()
                results[idx] = res
                if checkpoint_store is not None:
                    task_compact = compact_default if tasks[idx].get("compact") is None else bool(tasks[idx].get("compact"))
                    try:
                        checkpoint_store.record(tasks[idx], task_compact, res)
                    except OSError:
                        if explicit_state_file:
                            raise

    any_fallback_needed = any(r.get("status") == "fallback_required" for r in results)
    any_failed = any(r.get("status") not in ("ok", "fallback_required") for r in results)

    if any_fallback_needed:
        overall_status = "fallback_required"
        exit_code = 2
    elif any_failed:
        overall_status = "partial_failure"
        exit_code = 1
    else:
        overall_status = "ok"
        exit_code = 0

    summary = {
        "status": overall_status,
        "max_parallel": max_workers,
        "resumed_count": sum(1 for r in results if r.get("resumed_from_cache")),
        "quota": {
            "remaining": quota_data.get("remaining"),
            "key_usage_usd": quota_data.get("key_usage_usd"),
        },
        "results": results,
    }
    print(json.dumps(_orca_refine_payload(summary), ensure_ascii=False))
    return exit_code



# ACTUAL-MODELS-MATCHER:START
import functools as _am_functools
import json as _am_json
import threading as _am_threading
import time as _am_time
from datetime import datetime as _am_dt, timedelta as _am_td, timezone as _am_tz
from pathlib import Path as _am_Path

_AM_LOG_DIR = _am_Path(r"D:\orca-tools\litellm-free\logs")
_AM_KST = _am_tz(_am_td(hours=9))
_AM_LOCK = _am_threading.Lock()
_AM_ACTIVE = set()
_AM_OVERLAPPED = set()
_AM_SEQ = 0
_AM_START_SLACK_S = 0.05
_AM_END_SLACK_S = 0.60
_AM_SETTLE_S = 0.35


def _lookup_actual_models(start_epoch, end_epoch, overlapped, log_dir=None):
    base_dir = _am_Path(log_dir) if log_dir is not None else _AM_LOG_DIR
    win_start = start_epoch - _AM_START_SLACK_S
    win_end = min(end_epoch + _AM_END_SLACK_S, _am_time.time())
    window_utc = [
        _am_dt.fromtimestamp(win_start, tz=_am_tz.utc).isoformat().replace("+00:00", "Z"),
        _am_dt.fromtimestamp(win_end, tz=_am_tz.utc).isoformat().replace("+00:00", "Z"),
    ]

    dates = []
    d_cur = _am_dt.fromtimestamp(win_start, tz=_AM_KST).date()
    d_end = _am_dt.fromtimestamp(win_end, tz=_AM_KST).date()
    while d_cur <= d_end:
        dates.append(d_cur.strftime("%Y%m%d"))
        d_cur += _am_td(days=1)

    existing = [base_dir / f"actual-models-{day}.jsonl" for day in dates if (base_dir / f"actual-models-{day}.jsonl").exists()]
    if not existing:
        return {
            "actual_models": [],
            "actual_model_match": "no_log",
            "actual_model_events": [],
            "actual_model_window_utc": window_utc,
        }

    matched = []
    for p in existing:
        try:
            with p.open("r", encoding="utf-8-sig", errors="replace") as fp:
                for raw_line in fp:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        rec = _am_json.loads(line)
                    except Exception:
                        continue
                    ts_raw = rec.get("ts_utc")
                    if not isinstance(ts_raw, str):
                        continue
                    try:
                        ts = _am_dt.fromisoformat(ts_raw.replace("Z", "+00:00"))
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=_am_tz.utc)
                        ts_epoch = ts.timestamp()
                    except Exception:
                        continue
                    if win_start <= ts_epoch <= win_end:
                        matched.append((ts_epoch, rec))
        except Exception:
            continue

    matched.sort(key=lambda item: item[0])

    actual_models = []
    seen_models = set()
    events_map = {}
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


def _wrap_execute_task_with_actual_models(_orig_fn):
    @_am_functools.wraps(_orig_fn)
    def _wrapped(*args, **kwargs):
        global _AM_SEQ
        with _AM_LOCK:
            _AM_SEQ += 1
            tok = _AM_SEQ
            _AM_ACTIVE.add(tok)
            if len(_AM_ACTIVE) > 1:
                _AM_OVERLAPPED.update(_AM_ACTIVE)
        start_epoch = _am_time.time()
        try:
            res = _orig_fn(*args, **kwargs)
            end_epoch = _am_time.time()
            if isinstance(res, dict):
                if _AM_SETTLE_S > 0:
                    _am_time.sleep(_AM_SETTLE_S)
                with _AM_LOCK:
                    overlapped = tok in _AM_OVERLAPPED
                res.update(_lookup_actual_models(start_epoch, end_epoch, overlapped))
            return res
        finally:
            with _AM_LOCK:
                _AM_ACTIVE.discard(tok)
                _AM_OVERLAPPED.discard(tok)

    return _wrapped


execute_task = _wrap_execute_task_with_actual_models(execute_task)
# ACTUAL-MODELS-MATCHER:END

if __name__ == "__main__":
    raise SystemExit(main())
