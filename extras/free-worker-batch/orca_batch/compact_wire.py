"""A2A-COMPACT parsing, CHG/scope verification, and verify_cmd condensation."""

from __future__ import annotations

import re
import subprocess
from typing import Any

from .proc_tree import kill_process_tree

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
_CHG_LINE_SUFFIX_RE = re.compile(r":L?\d+(?:-L?\d+)?$")
_CHG_BARE_RANGE_RE = re.compile(r"^L?\d+(?:-L?\d+)?$")
_ABS_PATH_RE = re.compile(r"^(?:[A-Za-z]:)?/")

_VERIFY_SIGNAL_RE = re.compile(
    r"(?:^|\b)(?:FAILED|FAIL:|ERROR:|ERROR\b|Traceback\b|AssertionError|SyntaxError|TypeError|"
    r"ValueError|ImportError|ModuleNotFoundError|AttributeError|KeyError|NameError|RuntimeError|"
    r"error\s+TS\d+|error\[E\d+\]|short test summary info)|"
    r"^\s*E\s+|"
    r'File ".*", line \d+|'
    r":\d+(?::\d+)?:?\s*(?:error|failed)\b",
    re.IGNORECASE,
)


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
    last_key = ""
    for ln in lines:
        matches = list(_A2A_KEY_RE.finditer(ln))
        if not matches:
            # A CHG list that ends with a separator continues on the next line.
            if last_key == "CHG" and fields.get("CHG", "").endswith((";", ",")):
                fields["CHG"] += " " + ln
            continue
        last_key = matches[-1].group(1)
        for idx, m in enumerate(matches):
            key = m.group(1)
            val_start = m.end()
            val_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(ln)
            val = ln[val_start:val_end].strip()
            if val:
                fields[key] = val

    missing: list[str] = []
    reports_ok = fields.get("ST", "").upper() == "OK"
    for req in A2A_REQUIRED_KEYS:
        val = fields.get(req, "")
        if req == "ERR" and reports_ok:
            continue  # A success report may leave out an empty ERR.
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


def build_report_retry_prompt(task_id: str, output: str, missing: list[str], changed_files: list[str]) -> str:
    """Ask for the same report in valid format, without redoing the work."""
    return (
        f"{A2A_COMPACT_PREFIX}[TASK_ID] {task_id}\n\n"
        f"Your previous final reply was not a valid report (missing or invalid: {', '.join(missing)}). "
        "Do NOT edit files or run commands. Rewrite the reply below as a valid report and output only the report.\n"
        f"Files changed according to git: {'; '.join(changed_files) or 'none'}\n"
        "If the reply gives no test result, write TST:not-run(not reported). "
        "If it is empty or shows unfinished work, write ST:FAIL.\n\n"
        f"[PREVIOUS_REPLY]\n{(output or '').strip()[-3000:] or '(empty)'}"
    )


def _parse_chg_paths(chg_value: str) -> list[str]:
    """Parse an A2A CHG field into normalized file paths (ignoring (...) annotations)."""
    raw = (chg_value or "").strip()
    if not raw or raw.lower() in ("none", "n/a", "-"):
        return []
    depth = 0
    buf: list[str] = []
    for ch in raw:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            buf.append(ch)
    cleaned = "".join(buf)
    if cleaned.split("|")[0].strip().lower() == "none":
        return []
    entries: list[str] = []
    for part in re.split(r"[;,]", cleaned):
        entry = part.strip()
        if not entry:
            continue
        # "a.py:L1; L20-30" continues the previous path with more line ranges.
        if entries and _CHG_BARE_RANGE_RE.match(entry):
            continue
        entry = _CHG_LINE_SUFFIX_RE.sub("", entry)
        entry = entry.replace("\\", "/")
        while entry.startswith("./"):
            entry = entry[2:]
        entry = entry.rstrip("/")
        if entry:
            entries.append(entry)
    return entries


def resolve_strict_chg(task: dict[str, Any]) -> bool:
    """Code-edit tasks (allowed_paths set) fail on a false CHG report unless they opt out."""
    explicit = task.get("strict_chg_verify")
    return bool(task.get("allowed_paths")) if explicit is None else bool(explicit)


def normalize_rel_path(raw: str) -> str:
    """Normalize a repo-relative path without stripping leading dots on dotfiles/dotdirs."""
    p = str(raw).strip().strip('"').replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/") if _ABS_PATH_RE.match(p) else p.lstrip("/").rstrip("/")


def _match_reported_path(reported: str, candidates: set[str]) -> str | None:
    """Find the git path a reported path names."""
    if _ABS_PATH_RE.match(reported):
        hits = [c for c in candidates if reported.endswith("/" + c)]
        return max(hits, key=len, default=None)
    norm = normalize_rel_path(reported)
    if norm in candidates:
        return norm
    hits = [c for c in candidates if c.endswith("/" + norm)]
    return hits[0] if len(hits) == 1 else None


def _check_chg_mismatch(
    chg_value: str,
    changed_files: list[str],
    predirty: set[str] | None = None,
) -> dict[str, Any] | None:
    """Compare reported CHG paths vs actual git changed_files. None if they match.

    `predirty` holds paths already dirty before the worker ran. They never appear in
    changed_files, so a report naming one cannot be disproved and is not a mismatch.
    """
    reported = _parse_chg_paths(chg_value)
    actual_set = {normalize_rel_path(f) for f in (changed_files or [])}
    norm_predirty = {normalize_rel_path(f) for f in (predirty or set())}

    matched_actual: set[str] = set()
    unverified: list[str] = []
    for r in reported:
        hit = _match_reported_path(r, actual_set)
        if hit is not None:
            matched_actual.add(hit)
        elif _match_reported_path(r, norm_predirty) is None:
            unverified.append(r)

    unreported = sorted(actual_set - matched_actual)
    if not unreported and not unverified:
        return None
    return {
        "reported": sorted(set(reported)),
        "actual": sorted(actual_set),
        "unreported": unreported,
        "unverified": unverified,
    }


def _out_of_scope_paths(changed: set[str], allowed: list[str]) -> list[str]:
    norm_allowed = [normalize_rel_path(a) for a in allowed if str(a).strip()]
    bad = []
    for ch in sorted(normalize_rel_path(c) for c in changed):
        if not any(ch == a or ch.startswith(a + "/") for a in norm_allowed):
            bad.append(ch)
    return bad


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
    proc = subprocess.Popen(
        verify_cmd,
        cwd=cwd,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    timeout_note = ""
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        # Killing only the shell leaves its children holding the pipes open.
        kill_process_tree(proc)
        timeout_note = f"ERROR: timed out after {timeout_s}s\n"
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
    raw = (timeout_note + (stdout or "") + "\n" + (stderr or "")).strip()
    ok = proc.returncode == 0 and not timeout_note
    summary = (
        raw[-max_chars:]
        if ok and len(raw) > max_chars
        else (raw if ok else summarize_verify_failure(raw, max_chars=max_chars))
    )
    return ok, summary, raw


def run_verify(verify_cmd: str, cwd: str, timeout_s: int) -> tuple[bool, str]:
    ok, summary, _raw = run_verify_detailed(verify_cmd, cwd=cwd, timeout_s=timeout_s)
    return ok, summary
