#!/usr/bin/env python3
"""Aggregate structured free-worker timeout incidents and emit actionable fix candidates."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_LOG = Path(r"D:\Orca\orca-tools\litellm-free\logs\timeout-incidents.jsonl")
_TRACE_TOOL_RE = re.compile(r"^\+\d+s\s+([^\s(]+)")


def _extract_last_tool(tool_trace: Any) -> str:
    if not isinstance(tool_trace, list) or not tool_trace:
        return "(none)"
    last = str(tool_trace[-1]).strip()
    m = _TRACE_TOOL_RE.match(last)
    return m.group(1) if m else (last[:40] or "(none)")


def load_incidents(log_path: Path) -> tuple[list[dict[str, Any]], int]:
    if not log_path.is_file():
        return [], 0
    incidents: list[dict[str, Any]] = []
    malformed = 0
    for raw in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                incidents.append(obj)
            else:
                malformed += 1
        except json.JSONDecodeError:
            malformed += 1
    return incidents, malformed


def summarize_incidents(incidents: list[dict[str, Any]]) -> dict[str, Any]:
    by_kind: Counter[str] = Counter()
    by_model: Counter[str] = Counter()
    by_last_evt: Counter[str] = Counter()
    by_last_tool: Counter[str] = Counter()
    elapsed_vals: list[float] = []
    prompt_vals: list[int] = []
    fallback_hits = 0

    for rec in incidents:
        by_kind[str(rec.get("timeout_kind") or "unknown")] += 1
        by_model[str(rec.get("model") or "unknown")] += 1
        by_last_evt[str(rec.get("last_evt") or "unknown")] += 1
        by_last_tool[_extract_last_tool(rec.get("tool_trace"))] += 1
        if rec.get("fallback_used"):
            fallback_hits += 1
        el = rec.get("elapsed_s")
        if isinstance(el, (int, float)):
            elapsed_vals.append(float(el))
        pc = rec.get("prompt_chars")
        if isinstance(pc, (int, float)):
            prompt_vals.append(int(pc))

    total = len(incidents)
    suggestions: list[str] = []
    if total == 0:
        suggestions.append("No timeout incidents recorded yet.")
    else:
        if by_kind["idle"] >= max(2, total // 2):
            suggestions.append(
                f"High idle timeouts ({by_kind['idle']}/{total}): inspect upstream model stall or lower router_settings.timeout / switch primary alias."
            )
        if by_kind["wall"] >= max(2, total // 2):
            suggestions.append(
                f"High wall-clock timeouts ({by_kind['wall']}/{total}): split task scope, add context_pack, or start large edits on worker-flint at 360s."
            )
        if by_kind["provider"] > 0:
            suggestions.append(
                f"Provider 5xx/timeout errors ({by_kind['provider']}/{total}): check LiteLLM fallback chain order and upstream provider status."
            )
        top_tool, top_tool_n = by_last_tool.most_common(1)[0]
        if top_tool != "(none)" and top_tool_n >= 2:
            if top_tool in ("bash", "powershell", "shell"):
                suggestions.append(
                    f"Repeated hangs in `{top_tool}` ({top_tool_n}x): check for interactive prompts, hanging servers, or missing command timeouts."
                )
            elif top_tool in ("glob", "grep", "read", "list"):
                suggestions.append(
                    f"Repeated stalls during `{top_tool}` ({top_tool_n}x): tighten allowed_paths and pass context_pack to prevent broad directory scans."
                )
            else:
                suggestions.append(
                    f"Most frequent last tool before timeout: `{top_tool}` ({top_tool_n}x); inspect recent output_log_path entries."
                )
        top_model, top_model_n = by_model.most_common(1)[0]
        if top_model_n >= 3 and top_model_n / total >= 0.6:
            suggestions.append(
                f"Model concentration: `{top_model}` accounts for {top_model_n}/{total} timeouts; consider reordering fallback chain."
            )
        if prompt_vals and (sum(prompt_vals) / len(prompt_vals)) > 12000:
            suggestions.append(
                f"Large average prompt ({int(sum(prompt_vals) / len(prompt_vals))} chars): trim inline context via pack-context.py."
            )

    return {
        "total": total,
        "fallback_used_count": fallback_hits,
        "avg_elapsed_s": round(sum(elapsed_vals) / len(elapsed_vals), 2) if elapsed_vals else 0.0,
        "by_timeout_kind": dict(by_kind.most_common()),
        "by_model": dict(by_model.most_common()),
        "by_last_evt": dict(by_last_evt.most_common()),
        "by_last_tool": dict(by_last_tool.most_common()),
        "suggestions": suggestions,
    }


def format_report(summary: dict[str, Any], log_path: Path, malformed: int = 0) -> str:
    lines = [
        f"Timeout Incident Report ({log_path})",
        f"Total incidents: {summary['total']} (fallback_used={summary['fallback_used_count']}, avg_elapsed={summary['avg_elapsed_s']}s, malformed={malformed})",
    ]
    for label, key in (
        ("By timeout_kind", "by_timeout_kind"),
        ("By model", "by_model"),
        ("By last_evt", "by_last_evt"),
        ("By last tool", "by_last_tool"),
    ):
        bucket = summary[key]
        if bucket:
            rendered = ", ".join(f"{k}={v}" for k, v in bucket.items())
            lines.append(f"  {label}: {rendered}")
    lines.append("Fix candidates:")
    for item in summary["suggestions"]:
        lines.append(f"  - {item}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Summarize free-worker timeout incidents from JSONL logs")
    p.add_argument("--log", default=str(DEFAULT_TIMEOUT_LOG), help="Path to timeout-incidents.jsonl")
    p.add_argument("--json", action="store_true", help="Emit JSON summary instead of text")
    args = p.parse_args(argv)

    log_path = Path(args.log)
    incidents, malformed = load_incidents(log_path)
    summary = summarize_incidents(incidents)
    summary["log_path"] = str(log_path)
    summary["malformed_lines"] = malformed

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_report(summary, log_path, malformed=malformed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
