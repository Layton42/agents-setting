"""OpenCode 2 worker subprocess execution, stream parsing, and idle/wall/provider timeout handling."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .compact_wire import A2A_COMPACT_PREFIX, _accumulate_tokens
from .dlp_guard import _scan_text_for_secrets
from .telemetry import DEFAULT_TIMEOUT_LOG, build_opencode_env, record_timeout_incident

DEFAULT_IDLE_TIMEOUT_S = 240


def resolve_idle_timeout_s(
    task_obj: dict[str, Any] | None = None,
    explicit: int | None = None,
    default: int = DEFAULT_IDLE_TIMEOUT_S,
) -> int:
    raw = (
        task_obj.get("idle_timeout_s")
        if isinstance(task_obj, dict) and task_obj.get("idle_timeout_s") is not None
        else (explicit if explicit is not None else default)
    )
    val = int(raw)
    if val <= 0:
        raise ValueError(f"idle_timeout_s must be > 0, got {raw!r}")
    return val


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


def resolve_opencode_bin() -> str:
    for name in ("opencode2.exe", "opencode.exe", "opencode2.cmd", "opencode2", "opencode.cmd", "opencode"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError("opencode2 CLI not found in PATH")


def build_initial_prompt(
    task_id: str,
    task: dict[str, Any],
    prompt: str,
    cwd: str,
    allowed_paths: list[str],
    compact_enabled: bool,
    is_open_track: bool,
    context_pack_builder: Any,
) -> tuple[str, str | None, dict[str, Any] | None]:
    prefix_parts: list[str] = []
    if compact_enabled and "[A2A-COMPACT]" not in prompt:
        prefix_parts.append(A2A_COMPACT_PREFIX)
    if allowed_paths:
        env_tail = " Environment: Windows 11, PowerShell 7 (use native Windows paths directly; do NOT probe Linux paths)." if os.name == "nt" else ""
        prefix_parts.append(
            "[SCOPE] Modify ONLY: " + ", ".join(allowed_paths)
            + ". Do NOT create new crates/files outside this list. Start editing within 3 tool calls; do not scan unrelated directories."
            + env_tail + "\n\n"
        )
    elif os.name == "nt" and "[ENV]" not in prompt:
        prefix_parts.append("[ENV] Windows 11, PowerShell 7 (use native Windows paths directly; do NOT probe Linux paths).\n\n")
    if compact_enabled and f"T:{task_id}" not in prompt and f"[TASK_ID] {task_id}" not in prompt:
        prefix_parts.append(f"[TASK_ID] {task_id}\n\n")

    context_pack_error: str | None = None
    if isinstance(task.get("context_pack"), dict):
        packed_text, cp_err = context_pack_builder(cwd, task["context_pack"], allowed_paths=allowed_paths, is_open_track=is_open_track)
        if packed_text is not None:
            hit_secret = _scan_text_for_secrets(packed_text)
            if hit_secret:
                return prompt, cp_err, {"status": "blocked_sensitive_content", "error": f"Secret pattern ({hit_secret}) detected in context pack. Handle directly in agy/claude."}
        if cp_err and cp_err.lower().startswith("sensitive filename"):
            return prompt, cp_err, {"status": "blocked_sensitive_content", "error": cp_err}
        if packed_text:
            prefix_parts.append(f"[CONTEXT_PACK]\n{packed_text}\n\n")
        elif cp_err:
            context_pack_error = cp_err

    return ("".join(prefix_parts) + prompt if prefix_parts else prompt), context_pack_error, None


def run_opencode_once(
    opencode_bin: str,
    model: str,
    prompt: str,
    cwd: str,
    files: list[str],
    timeout_s: int,
    max_429_retries: int,
    idle_timeout_s: int | None = None,
    *,
    task_id: str | None = None,
    env: dict[str, str] | None = None,
    fallback_used: bool = False,
    auto_log_timeout: bool = True,
    timeout_log_path: Path | None = DEFAULT_TIMEOUT_LOG,
) -> dict[str, Any]:
    resolved_idle = resolve_idle_timeout_s(explicit=idle_timeout_s)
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

    worktree_name = Path(cwd).name if cwd else None
    proc_env = env if env is not None else build_opencode_env(task_id=task_id, worktree=worktree_name)
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "stdin": prompt_fp if prompt_fp is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if proc_env is not None:
        popen_kwargs["env"] = proc_env

    start = time.monotonic()
    proc = subprocess.Popen(cmd, **popen_kwargs)

    text_parts: list[str] = []
    stderr_lines: list[str] = []
    tool_trace: list[str] = []
    abort_reason: str | None = None
    abort_detail: str | None = None
    timeout_kind: str | None = None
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
        nonlocal abort_reason, abort_detail, timeout_kind, rate_limit_hits
        nonlocal cost, tokens, last_activity, last_event_type, last_error_msg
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
                    abort_reason, abort_detail = "data_policy_404", msg[:300]
                    kill_process_tree(proc)
                    return
                if status == 429 or "rate-limit" in low or "rate_limit" in low or "429" in low:
                    rate_limit_hits += 1
                    if rate_limit_hits >= max_429_retries:
                        abort_reason, abort_detail = "rate_limited_429", msg[:300]
                        kill_process_tree(proc)
                        return
                if etype == "error" and (status in (500, 502, 503, 504) or "timeout" in low or "timed out" in low):
                    abort_reason, timeout_kind = "timeout", "provider"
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
            abort_reason, timeout_kind = "timeout", "wall"
            extra = last_error_msg or (" | ".join(stderr_lines[-2:]) if stderr_lines else "")
            abort_detail = (
                f"exceeded {timeout_s}s (last_evt={last_event_type}, idle={int(now - last_activity)}s)"
                + (f" :: {extra[:200]}" if extra else "")
            )
            kill_process_tree(proc)
            break
        if resolved_idle > 0 and (now - last_activity) >= resolved_idle:
            abort_reason, timeout_kind = "timeout", "idle"
            extra = last_error_msg or (" | ".join(stderr_lines[-2:]) if stderr_lines else "")
            abort_detail = (
                f"idle {resolved_idle}s without events (last_evt={last_event_type})"
                + (f" :: {extra[:200]}" if extra else "")
            )
            kill_process_tree(proc)
            break
        time.sleep(0.5)

    t_out.join(timeout=3)
    t_err.join(timeout=3)
    if prompt_fp is not None:
        prompt_fp.close()
    elapsed = round(time.monotonic() - start, 2)
    output_text = "\n".join(text_parts).strip()

    if abort_reason:
        res_out: dict[str, Any] = {
            "ok": False,
            "reason": abort_reason,
            "error": abort_detail or abort_reason,
            "output": output_text,
            "elapsed_s": elapsed,
            "cost": cost,
            "tokens": tokens,
            "tool_trace": tool_trace,
            "last_evt": last_event_type,
        }
        if timeout_kind:
            res_out["timeout_kind"] = timeout_kind
        if abort_reason == "timeout" and auto_log_timeout:
            record_timeout_incident(
                task_id=task_id or "direct",
                model=model,
                fallback_used=fallback_used,
                elapsed_s=elapsed,
                idle_timeout_s=resolved_idle,
                timeout_s=timeout_s,
                timeout_kind=timeout_kind or "wall",
                last_evt=last_event_type,
                tool_trace=tool_trace,
                prompt_chars=len(prompt),
                output_chars=len(output_text),
                actual_models=[],
                error=abort_detail or abort_reason,
                output_log_path=None,
                log_path=timeout_log_path,
            )
        return res_out

    if proc.returncode != 0:
        err_msg = "\n".join(stderr_lines[-5:]).strip() or f"exit code {proc.returncode}"
        return {
            "ok": False,
            "reason": "process_error",
            "error": err_msg,
            "output": output_text,
            "elapsed_s": elapsed,
            "cost": cost,
            "tokens": tokens,
            "tool_trace": tool_trace,
            "last_evt": last_event_type,
        }

    return {
        "ok": True,
        "reason": "ok",
        "error": None,
        "output": output_text,
        "elapsed_s": elapsed,
        "cost": cost,
        "tokens": tokens,
    }
