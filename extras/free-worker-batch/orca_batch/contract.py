"""Coordinator -> worker contract fields: grammar check and rendering.

A task may set `rule`, `inv`, `deny`, and `post` (string or list of strings).
Tasks that set none of them are left alone.
"""

from __future__ import annotations

import re
from typing import Any

CONTRACT_KEYS = ("rule", "inv", "deny", "post")

_BACKTICKED_RE = re.compile(r"`[^`]*`")
# "!edit" or "! edit", but not "!=" and not sentence punctuation such as "done!".
_BARE_NEGATION_RE = re.compile(r"""(?<![\w!)\]`'"])!\s*(?=[\w.*/\\"'(\[])""")
_SINGLE_PIPE_RE = re.compile(r"(?<!\|)\|(?!\|)")
_MATH_SYMBOLS = "∀∃⇒¬∈≠"


def _items(task: dict[str, Any], key: str) -> list[Any]:
    value = task.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def has_contract(task: dict[str, Any]) -> bool:
    return any(task.get(k) is not None for k in CONTRACT_KEYS)


def contract_text(task: dict[str, Any], *, include_deny: bool = True) -> str:
    keys = CONTRACT_KEYS if include_deny else tuple(k for k in CONTRACT_KEYS if k != "deny")
    return "\n".join(str(v) for k in keys for v in _items(task, k))


def _check_item(key: str, text: str) -> list[str]:
    errors: list[str] = []
    if "\n" in text:
        errors.append("must be a single line; use a list for several entries")
    if key == "post":
        return errors  # A verbatim command: "!" and "|" belong to the shell.
    prose = _BACKTICKED_RE.sub("``", text)
    if _BARE_NEGATION_RE.search(prose):
        errors.append("bare '!' negation is ambiguous; use `deny` or write MUST_NOT (wrap code in backticks)")
    if _SINGLE_PIPE_RE.search(prose):
        errors.append("single '|' is the field separator; use '||' for or (wrap code in backticks)")
    found = sorted({ch for ch in prose if ch in _MATH_SYMBOLS})
    if found:
        errors.append(f"use ASCII operators instead of {' '.join(found)}")
    if key == "rule":
        sides = prose.split("=>")
        if len(sides) != 2 or not all(s.strip() for s in sides):
            errors.append("must be exactly one 'condition => effect'")
    return errors


def validate_contract(task: dict[str, Any]) -> list[str]:
    """Return grammar errors, or [] when the contract is valid or absent."""
    if not has_contract(task):
        return []
    errors: list[str] = []
    if not task.get("allowed_paths"):
        errors.append("allowed_paths: required when contract fields are used")
    if not _items(task, "post"):
        errors.append("post: required; give the verify command and expected result")
    for key in CONTRACT_KEYS:
        for n, item in enumerate(_items(task, key), 1):
            if not isinstance(item, str) or not item.strip():
                errors.append(f"{key}[{n}]: must be a non-empty string")
                continue
            errors.extend(f"{key}[{n}]: {msg}" for msg in _check_item(key, item.strip()))
    return errors


def validate_contracts(tasks: list[dict[str, Any]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for idx, task in enumerate(tasks, 1):
        errors = validate_contract(task)
        if errors:
            out[str(task.get("id") or f"task_{idx}")] = errors
    return out


# ---- The same grammar written as text: Orca worker specs and subagent briefs ----

_TEXT_KEY_RE = re.compile(r"(?:^|\s\|)\s*(SPEC|OWN|RO|DENY|USER_CONSTRAINT|RULE|INV|REJECT|POST)\s*:")
_READ_ONLY_RE = re.compile(
    r"read[- ]only|\b(?:do not|don't|never) (?:edit|modify|change|write) (?:any )?(?:files?|code)\b|"
    r"\bno (?:file )?(?:edits|changes)\b|읽기 전용|파일[은을]?\s*(?:수정|변경|편집)하지",
    re.IGNORECASE,
)
# An imperative at the start of a line or sentence, so "find what to fix" does not count.
_EDIT_RE = re.compile(
    r"(?:^|[.!?:]\s+|\n\s*(?:[-*]|\d+\.)?\s*)(?:please\s+)?"
    r"(?:implement|fix|refactor|rewrite|modify|edit|add|update|rename|migrate|patch)\b|"
    r"(?:구현|수정|추가|리팩터링|변경)(?:해|하세요|하라|할 것)|고쳐",
    re.IGNORECASE,
)


def parse_contract_text(text: str) -> dict[str, list[str]]:
    """Collect contract keys from a spec, e.g. 'OWN:[a.py] | DENY:[b]' or one key per line."""
    fields: dict[str, list[str]] = {}
    for line in text.splitlines():
        matches = list(_TEXT_KEY_RE.finditer(line))
        for idx, m in enumerate(matches):
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(line)
            value = line[m.end():end].strip()
            if value.startswith("[") and value.endswith("]"):
                value = value[1:-1].strip()
            if value and value.lower() != "none":
                fields.setdefault(m.group(1), []).append(value)
    return fields


def _split_outside_backticks(value: str, sep: str = ";") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_bt = False
    for ch in value:
        if ch == "`":
            in_bt = not in_bt
        if ch == sep and not in_bt:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def lint_contract_text(text: str) -> list[str]:
    """Return problems in a worker spec. Research and review specs need no contract."""
    fields = parse_contract_text(text)
    errors: list[str] = []
    has_edit_fields = bool({"OWN", "RULE", "INV", "POST"} & set(fields))
    has_edit_verb = bool(_EDIT_RE.search(text))
    read_only = "OWN" not in fields and (
        bool(_READ_ONLY_RE.search(text))
        or ("RO" in fields and not has_edit_fields and not has_edit_verb)
    )
    edits_code = has_edit_fields or has_edit_verb
    if edits_code and not read_only:
        if "OWN" not in fields:
            errors.append("OWN: missing; list the paths the worker may edit")
        if "POST" not in fields:
            errors.append("POST: missing; give the verify command and expected result")
    for key in ("RULE", "INV", "DENY"):
        for value in fields.get(key, []):
            for item in _split_outside_backticks(value):
                if item.strip():
                    errors.extend(f"{key}: {msg}" for msg in _check_item(key.lower(), item.strip()))
    return list(dict.fromkeys(errors))


def render_contract(task: dict[str, Any]) -> str:
    """Render the contract block, one entry per line. Empty when no field is set."""
    lines = [f"{key.upper()}: {str(item).strip()}" for key in CONTRACT_KEYS for item in _items(task, key)]
    if not lines:
        return ""
    return "[CONTRACT] Every line below is binding.\n" + "\n".join(lines) + "\n\n"
