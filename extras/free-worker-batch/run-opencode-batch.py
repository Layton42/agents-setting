#!/usr/bin/env python3
"""Safe dynamic workflow & batch runner for OpenCode 2 (litellm-free/* only).

Thin CLI/orchestration entrypoint delegating allowlist/DLP, A2A-COMPACT wire
parsing, checkpoints/context-packing, subprocess execution, and telemetry to
`orca_batch/`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from orca_batch.checkpoint import (
    BatchCheckpointStore,
    _build_opt_in_context_pack,
    _git_changed_paths,
    _git_dirty_paths,
    _git_head_sha,
    compute_paths_state_hash,
    compute_task_input_hash,
)
from orca_batch.compact_wire import (
    A2A_COMPACT_PREFIX,
    A2A_HALT_STATUSES,
    A2A_KNOWN_KEYS,
    A2A_REQUIRED_KEYS,
    A2A_VALID_STATUSES,
    _accumulate_tokens,
    _check_chg_mismatch,
    _out_of_scope_paths,
    _parse_chg_paths,
    build_report_retry_prompt,
    parse_a2a_compact,
    resolve_strict_chg,
    run_verify,
    run_verify_detailed,
    summarize_verify_failure,
)
from orca_batch.contract import validate_contracts
from orca_batch.dlp_guard import (
    ALLOWED_MODELS,
    DEFAULT_FALLBACKS,
    OPEN_TRACK_MODELS,
    QUOTA_SCRIPT,
    SECRET_PATTERNS,
    SENSITIVE_FILENAME_RE,
    TEXT_SCAN_EXTS,
    ZDR_ONLY_PATHS_FILE,
    _is_under_path,
    _scan_text_for_secrets,
    check_quota,
    load_zdr_only_paths,
    validate_tasks_sensitivity as _validate_tasks_sensitivity_impl,
)
from orca_batch.preflight import run_preflight_gate
from orca_batch.telemetry import (
    DEFAULT_AM_SETTLE_S,
    DEFAULT_ARTIFACT_DIR,
    DEFAULT_AUDIT_LOG_DIR,
    DEFAULT_MAX_INLINE_OUTPUT,
    DEFAULT_TIMEOUT_LOG,
    ActualModelTracker,
    _attach_telemetry,
    _truncate_inline_output,
    _write_artifact_log,
    build_opencode_env,
    lookup_actual_models,
    record_timeout_incident,
    refine_payload_actual_models,
)
from orca_batch.worker_proc import (
    DEFAULT_IDLE_TIMEOUT_S,
    build_initial_prompt,
    kill_process_tree,
    resolve_idle_timeout_s,
    resolve_opencode_bin,
    run_opencode_once,
)

HARD_MAX_PARALLEL = 3
HARD_MAX_VERIFY_RETRIES = 2
_AM_SETTLE_S = DEFAULT_AM_SETTLE_S
_ACTUAL_MODEL_TRACKER = ActualModelTracker()


def validate_tasks_sensitivity(
    tasks: list[dict[str, Any]],
    zdr_only_paths: list[Path] | None = None,
) -> dict[str, Any] | None:
    return _validate_tasks_sensitivity_impl(
        tasks, zdr_only_paths=zdr_only_paths, zdr_only_paths_file=ZDR_ONLY_PATHS_FILE
    )


def execute_task(
    opencode_bin: str,
    task: dict[str, Any],
    default_timeout: int,
    max_429_retries: int,
    allow_fallback: bool,
    compact: bool = True,
    artifact_dir: Path | None = DEFAULT_ARTIFACT_DIR,
    max_inline_output: int = DEFAULT_MAX_INLINE_OUTPUT,
    default_idle_timeout: int = DEFAULT_IDLE_TIMEOUT_S,
    *,
    track_actual_models: bool = True,
    audit_log_dir: Path | None = None,
    settle_s: float | None = None,
    timeout_log_path: Path | None = DEFAULT_TIMEOUT_LOG,
) -> dict[str, Any]:
    task_id = str(task.get("id") or task.get("name") or "task")
    model = str(task.get("model") or "litellm-free/worker-flint")
    prompt = str(task.get("prompt") or "").strip()
    cwd = str(task.get("cwd") or os.getcwd())
    files = [str(f) for f in (task.get("files") or [])]
    allowed_paths = [str(x) for x in (task.get("allowed_paths") or [])]
    timeout_s = int(task.get("timeout_s") or default_timeout)
    idle_timeout_s = resolve_idle_timeout_s(task, default=default_idle_timeout)
    verify_cmd = task.get("verify_cmd")
    max_retries = min(max(0, int(task.get("max_retries", 1 if verify_cmd else 0))), HARD_MAX_VERIFY_RETRIES)
    compact_enabled = compact if task.get("compact") is None else bool(task.get("compact"))
    strict_chg = resolve_strict_chg(task)

    fallback_model = task.get("fallback_model")
    if fallback_model is None and allow_fallback:
        fallback_model = DEFAULT_FALLBACKS.get(model)
    if model not in ALLOWED_MODELS:
        return {"id": task_id, "status": "rejected", "error": f"Disallowed model: {model}"}
    if fallback_model and fallback_model not in ALLOWED_MODELS:
        return {"id": task_id, "status": "rejected", "error": f"Disallowed fallback_model: {fallback_model}"}
    if not prompt:
        return {"id": task_id, "status": "rejected", "error": "Empty prompt"}

    current_model, fallback_used = model, False
    is_open_track = (model in OPEN_TRACK_MODELS) or (str(fallback_model or "") in OPEN_TRACK_MODELS)
    prompt, context_pack_error, block = build_initial_prompt(
        task_id, task, prompt, cwd, allowed_paths, compact_enabled, is_open_track, _build_opt_in_context_pack
    )
    if block is not None:
        return {
            "id": task_id, "status": block["status"], "model_used": current_model, "fallback_used": fallback_used,
            "attempts": 0, "elapsed_s": 0.0, "verify_ok": None, "output": "", "cost": 0.0,
            "error": block["error"], "context_pack_error": context_pack_error,
        }

    tok_am, start_am = _ACTUAL_MODEL_TRACKER.begin() if track_actual_models else (None, 0.0)
    eff_settle = _AM_SETTLE_S if settle_s is None else settle_s

    def finalize(payload: dict[str, Any], changed: list[str], tokens: dict[str, Any]) -> dict[str, Any]:
        if context_pack_error:
            payload["context_pack_error"] = context_pack_error
        out = _attach_telemetry(payload, tokens, compact_enabled, artifact_dir=artifact_dir, max_inline_output=max_inline_output, changed_files=changed)
        if tok_am is not None:
            out.update(_ACTUAL_MODEL_TRACKER.finish(tok_am, start_am, settle_s=eff_settle, log_dir=audit_log_dir))
        return out

    def stop(status: str, error: str, changed: list[str], **extra: Any) -> dict[str, Any]:
        if report_retries and "report_retries" not in extra:
            extra["report_retries"] = report_retries
        return finalize({
            "id": task_id, "status": status, "model_used": current_model, "fallback_used": fallback_used,
            "attempts": attempts, "elapsed_s": total_elapsed, "verify_ok": verify_ok,
            "output": last_res.get("output", ""), "cost": total_cost, "error": error, **extra,
        }, changed, total_tokens)

    before_dirty, before_head = _git_dirty_paths(cwd), _git_head_sha(cwd)
    active_prompt, attempts, total_elapsed, total_cost = prompt, 0, 0.0, 0.0
    total_tokens: dict[str, Any] = {}
    last_res: dict[str, Any] = {}
    verify_ok: bool | None = None
    last_chg_mismatch: dict[str, Any] | None = None
    chg_correction_used, report_retries, effective_max_retries = 0, 0, max_retries
    compact_st: str | None = None
    chg_error = "Reported CHG does not match actual git diff (strict_chg_verify)."
    worker_env = build_opencode_env(task_id=task_id, worktree=Path(cwd).name if cwd else None)

    try:
        while attempts <= effective_max_retries:
            attempts += 1
            res = run_opencode_once(
                opencode_bin=opencode_bin, model=current_model, prompt=active_prompt, cwd=cwd, files=files,
                timeout_s=timeout_s, max_429_retries=max_429_retries, idle_timeout_s=idle_timeout_s,
                task_id=task_id, env=worker_env, fallback_used=fallback_used,
                auto_log_timeout=False, timeout_log_path=timeout_log_path,
            )
            total_elapsed = round(total_elapsed + res["elapsed_s"], 2)
            total_cost += float(res.get("cost") or 0.0)
            if isinstance(res.get("tokens"), dict):
                _accumulate_tokens(total_tokens, res["tokens"])
            last_res = res
            changed_files = _git_changed_paths(cwd, before_dirty, before_head)

            if not res["ok"]:
                if res["reason"] == "timeout" and fallback_model and not fallback_used:
                    record_timeout_incident(
                        task_id=task_id, model=current_model, fallback_used=False, elapsed_s=res["elapsed_s"],
                        idle_timeout_s=idle_timeout_s, timeout_s=timeout_s, timeout_kind=str(res.get("timeout_kind") or "wall"),
                        last_evt=str(res.get("last_evt") or "unknown"), tool_trace=list(res.get("tool_trace") or []),
                        prompt_chars=len(active_prompt), output_chars=len(str(res.get("output") or "")),
                        actual_models=[], error=str(res.get("error") or "timeout"), output_log_path=None, log_path=timeout_log_path,
                    )
                if res["reason"] in ("rate_limited_429", "timeout") and fallback_model and not fallback_used:
                    current_model, fallback_used = fallback_model, True
                    attempts -= 1
                    continue
                status = "fallback_required" if res["reason"] in ("rate_limited_429", "data_policy_404") else "failed"
                payload: dict[str, Any] = {
                    "id": task_id, "status": status, "model_used": current_model, "fallback_used": fallback_used,
                    "attempts": attempts, "elapsed_s": total_elapsed, "verify_ok": verify_ok,
                    "output": res["output"], "cost": total_cost, "error": res["error"],
                }
                if res.get("tool_trace"):
                    payload["tool_trace"] = list(res["tool_trace"])
                out = finalize(payload, changed_files, total_tokens)
                if res["reason"] == "timeout":
                    record_timeout_incident(
                        task_id=task_id, model=current_model, fallback_used=fallback_used, elapsed_s=res["elapsed_s"],
                        idle_timeout_s=idle_timeout_s, timeout_s=timeout_s, timeout_kind=str(res.get("timeout_kind") or "wall"),
                        last_evt=str(res.get("last_evt") or "unknown"), tool_trace=list(res.get("tool_trace") or []),
                        prompt_chars=len(active_prompt), output_chars=len(str(res.get("output") or "")),
                        actual_models=list(out.get("actual_models") or []), error=str(res.get("error") or "timeout"),
                        output_log_path=out.get("output_log_path"), log_path=timeout_log_path,
                    )
                return out

            if allowed_paths:
                bad_paths = _out_of_scope_paths(set(changed_files), allowed_paths)
                if bad_paths:
                    return finalize({
                        "id": task_id, "status": "scope_violation", "model": current_model, "attempts": attempts,
                        "elapsed_s": total_elapsed, "out_of_scope": bad_paths, "output": res["output"], "cost": total_cost,
                        "error": f"Modified/created files outside allowed_paths: {', '.join(bad_paths)}",
                    }, changed_files, total_tokens)

            last_chg_mismatch = None
            if compact_enabled:
                parsed = parse_a2a_compact(res["output"])
                fields = parsed["compact_fields"]
                compact_st = fields.get("ST")
                if compact_st in A2A_HALT_STATUSES:
                    return stop(compact_st.lower(), f"Worker halted with ST:{compact_st}", changed_files)
                if not parsed["compact_ok"]:
                    missing = parsed["compact_missing"]
                    if report_retries:
                        return stop("report_malformed", f"Report still invalid after one re-request: {', '.join(missing)}", changed_files, report_retries=1)
                    # Costs one extra call but no verify retry.
                    _write_artifact_log(artifact_dir, task_id, "-malformed", f"missing: {', '.join(missing)}\n{res['output']}")
                    report_retries, effective_max_retries = 1, effective_max_retries + 1
                    active_prompt = build_report_retry_prompt(task_id, res["output"], missing, changed_files)
                    continue
                if compact_st == "OK" and _git_head_sha(cwd) != "NO_GIT":
                    chg_mismatch = _check_chg_mismatch(fields.get("CHG", ""), changed_files, before_dirty)
                    last_chg_mismatch = chg_mismatch
                    if chg_mismatch is not None:
                        if chg_correction_used < 1 and (strict_chg or max_retries > 0):
                            chg_correction_used, effective_max_retries = 1, effective_max_retries + 1
                            active_prompt = (
                                f"{prompt}\n\nCHG mismatch vs actual git diff:\n"
                                f"reported={chg_mismatch['reported']} actual={chg_mismatch['actual']}\n"
                                f"unreported={chg_mismatch['unreported']} unverified={chg_mismatch['unverified']}\n\n"
                                "Update the code so the CHG field matches the actual git diff, or report CHG:none if no files changed. Re-emit the full A2A-COMPACT reply."
                            )
                            continue
                        if strict_chg:
                            return stop("chg_mismatch", chg_error, changed_files, chg_mismatch=chg_mismatch)

            if verify_cmd:
                verify_ok, verify_output, raw_verify = run_verify_detailed(str(verify_cmd), cwd=cwd, timeout_s=timeout_s)
                if verify_ok:
                    break
                verify_log_path = _write_artifact_log(artifact_dir, task_id, f"-attempt{attempts}-verify", raw_verify)
                if attempts - report_retries - chg_correction_used <= max_retries:
                    active_prompt = f"{prompt}\n\nPrevious attempt failed verification (`{verify_cmd}`):\n{verify_output}\n\nFix the failure and verify."
                    continue
                extra = {"verify_log_path": verify_log_path} if verify_log_path else {}
                return stop("fallback_required", f"Verification failed after {attempts} attempts", changed_files, verify_output=verify_output, **extra)
            break

        final_changed = _git_changed_paths(cwd, before_dirty, before_head)
        if strict_chg and last_chg_mismatch is not None:
            return stop("chg_mismatch", chg_error, final_changed, chg_mismatch=last_chg_mismatch)
        if compact_st == "FAIL" and not verify_cmd:
            return stop("worker_failed", "Worker reported ST:FAIL and no verify_cmd was set to check it.", final_changed)
        payload = {
            "id": task_id, "status": "ok", "model_used": current_model, "fallback_used": fallback_used,
            "attempts": attempts, "elapsed_s": total_elapsed, "verify_ok": verify_ok,
            "output": last_res.get("output", ""), "cost": total_cost,
        }
        if last_chg_mismatch is not None:
            payload["chg_mismatch"] = last_chg_mismatch
        if report_retries:
            payload["report_retries"] = report_retries
        return finalize(payload, final_changed, total_tokens)
    except Exception:
        if tok_am is not None:
            _ACTUAL_MODEL_TRACKER.discard(tok_am)
        raise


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
    p.add_argument("--idle-timeout", type=int, default=DEFAULT_IDLE_TIMEOUT_S, help="Idle timeout in seconds when no events arrive (default: 240)")
    p.add_argument("--max-429-retries", type=int, default=2, help="Abort after N 429 retry events (default: 2)")
    p.add_argument("--threshold", type=int, default=50, help="OpenRouter daily quota threshold (default: 50)")
    p.add_argument("--artifact-dir", default=str(DEFAULT_ARTIFACT_DIR), help="Directory for offloaded raw worker/verify logs")
    p.add_argument("--max-inline-output", type=int, default=DEFAULT_MAX_INLINE_OUTPUT, help="Max characters kept inline in result JSON output (default: 800; 0 disables)")
    p.add_argument("--resume", action="store_true", help="Skip previously succeeded tasks whose input and post-run file hashes still match")
    p.add_argument("--state-file", default=None, help="Checkpoint state JSON path for --resume")
    p.add_argument("--report-timeouts", action="store_true", help="Summarize timeout-incidents.jsonl and exit")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    if args.report_timeouts:
        return subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "report-timeouts.py")], check=False).returncode

    idle_timeout_default = resolve_idle_timeout_s(explicit=args.idle_timeout)
    if args.tasks:
        raw = sys.stdin.read() if args.tasks == "-" else Path(args.tasks).read_text(encoding="utf-8")
        loaded = json.loads(raw)
        if not isinstance(loaded, list) or not loaded:
            print(json.dumps({"status": "error", "error": "--tasks must be a non-empty JSON array"}))
            return 1
        tasks: list[dict[str, Any]] = loaded
    elif args.prompt:
        tasks = [{"id": "single", "model": args.model, "fallback_model": args.fallback, "prompt": args.prompt, "cwd": args.cwd, "files": args.file, "verify_cmd": args.verify_cmd}]
    else:
        print(json.dumps({"status": "error", "error": "Provide either --tasks or --prompt"}))
        return 1

    for t in tasks:
        m, fb = str(t.get("model") or "litellm-free/worker-flint"), t.get("fallback_model")
        if m not in ALLOWED_MODELS:
            print(json.dumps({"status": "error", "error": f"Disallowed model: {m}", "allowed": sorted(ALLOWED_MODELS)}))
            return 1
        if fb is not None and fb not in ALLOWED_MODELS:
            print(json.dumps({"status": "error", "error": f"Disallowed fallback_model: {fb}", "allowed": sorted(ALLOWED_MODELS)}))
            return 1

    contract_errors = validate_contracts(tasks)
    if contract_errors:
        print(json.dumps({"status": "invalid_contract", "errors": contract_errors}))
        return 1

    dlp_block = validate_tasks_sensitivity(tasks)
    if dlp_block is not None:
        print(json.dumps(dlp_block))
        return 1

    allow_fallback, compact_default = not args.no_fallback, not args.no_compact
    artifact_dir = Path(args.artifact_dir) if args.artifact_dir else None
    max_inline_output = int(args.max_inline_output)
    state_path = Path(args.state_file) if args.state_file else (Path(f"{args.tasks}.state.json") if args.tasks and args.tasks != "-" else None)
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
            print(json.dumps({"status": status_map.get(quota_code, "quota_error"), "quota": quota_data}))
            return quota_code

        def record_cp(idx: int, res: dict[str, Any]) -> None:
            if checkpoint_store is None:
                return
            try:
                checkpoint_store.record(tasks[idx], compact_default if tasks[idx].get("compact") is None else bool(tasks[idx].get("compact")), res)
            except OSError:
                if args.state_file:
                    raise

        for idx, blocked in run_preflight_gate([(i, tasks[i]) for i in pending_indices], args.timeout).items():
            results[idx] = blocked
            pending_indices.remove(idx)
            record_cp(idx, blocked)

        if pending_indices:
            opencode_bin = resolve_opencode_bin()
            max_workers = min(max(1, args.max_parallel), HARD_MAX_PARALLEL, len(pending_indices))
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                future_map = {
                    pool.submit(execute_task, opencode_bin, tasks[idx], args.timeout, args.max_429_retries, allow_fallback, compact_default, artifact_dir, max_inline_output, idle_timeout_default): idx
                    for idx in pending_indices
                }
                for fut in concurrent.futures.as_completed(future_map):
                    idx = future_map[fut]
                    results[idx] = fut.result()
                    record_cp(idx, results[idx])

    any_fallback = any(r.get("status") == "fallback_required" for r in results)
    any_failed = any(r.get("status") not in ("ok", "fallback_required") for r in results)
    overall_status, exit_code = ("fallback_required", 2) if any_fallback else (("partial_failure", 1) if any_failed else ("ok", 0))
    summary = {
        "status": overall_status, "max_parallel": max_workers,
        "resumed_count": sum(1 for r in results if r.get("resumed_from_cache")),
        "quota": {"remaining": quota_data.get("remaining"), "key_usage_usd": quota_data.get("key_usage_usd")},
        "results": results,
    }
    print(json.dumps(refine_payload_actual_models(summary)))  # ASCII: a cp949 pipe cannot encode worker text
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
