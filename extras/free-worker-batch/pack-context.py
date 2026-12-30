#!/usr/bin/env python3
"""Lightweight context packer (Tree Shaking for Orca workers).

Extracts target file symbol maps, 1-hop local imports/callers, and optional
symbol line snippets while skipping sensitive files and heavy build directories.
Stdlib-only; uses ripgrep (`rg`) for caller lookup when available.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_MAX_RELATED = 8
DEFAULT_MAX_CHARS = 6000
DEFAULT_MAX_BRAIN_CHARS = 1200
DEFAULT_MAX_LESSONS = 5
DEFAULT_MAX_LESSONS_CHARS = 800
DEFAULT_L1_CARD_CHARS = 300
MAX_SCAN_BYTES = 512_000
MAX_SNIPPET_LINES = 80

DEFAULT_BRAIN_ROOT = Path(r"<OBSIDIAN_VAULT_DIR>")
DEFAULT_COS_CONFIG = Path(r"<COS_MESH_DIR>\cos.json")
BRAIN_SKIP_DIRS = {
    ".git",
    ".obsidian",
    ".brain-index",
    "staging",
    "profile",
    "raw",
    "_review",
    "inbox",
    "sessions",
}
BRAIN_DENY_STATUSES = {"archived", "superseded"}
BRAIN_DENY_REVIEWS = {"ai_draft"}

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "target",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "_bak_archive",
    ".next",
    ".turbo",
}

SOURCE_EXTS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".rs",
    ".go",
    ".ps1",
    ".psm1",
}

SENSITIVE_NAME_RE = re.compile(
    r"^(?:"
    r"\.env(?:\.(?!example$|sample$|template$)[A-Za-z0-9_.-]+)?|"
    r".+\.(?:pem|key|p12|pfx)|"
    r"id_rsa(?:\.pub)?|"
    r"id_ed25519(?:\.pub)?|"
    r"credentials(?:[._-][A-Za-z0-9_-]+)?\.json|"
    r"secrets?(?:[._-][A-Za-z0-9_-]+)?\.(?:json|ya?ml|toml|env|txt)"
    r")$",
    re.IGNORECASE,
)

BACKUP_NAME_RE = re.compile(r"\.bak-\d{8}", re.IGNORECASE)

_JS_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:(class|interface|type|function)\s+([A-Za-z_$][A-Za-z0-9_$]*)"
    r"|(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"
)
_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]+?\s+from\s+)?|require\(\s*)['"](\.[^'"]+)['"]"""
)

_RUST_SYMBOL_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(fn|struct|enum|trait|impl)\s+([A-Za-z_][A-Za-z0-9_<>:]*)"
)
_RUST_MOD_RE = re.compile(r"^\s*(?:pub\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;")
_RUST_USE_RE = re.compile(r"^\s*(?:pub\s+)?use\s+crate::([A-Za-z_][A-Za-z0-9_]*)")

_GO_SYMBOL_RE = re.compile(
    r"^\s*(?:(func)\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)|(type)\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:struct|interface))"
)

_PS1_SYMBOL_RE = re.compile(
    r"^\s*(?:function|filter)\s+([A-Za-z_][A-Za-z0-9_-]*)", re.IGNORECASE
)


def is_sensitive_path(path: Path) -> bool:
    for part in path.parts:
        if SENSITIVE_NAME_RE.match(part):
            return True
    return False


def _is_ignored_rel(rel: Path) -> bool:
    for part in rel.parts[:-1]:
        if part in IGNORED_DIRS:
            return True
    if BACKUP_NAME_RE.search(rel.name):
        return True
    return is_sensitive_path(rel)


def _norm_rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _estimate_brace_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    saw_open = False
    for idx in range(start_idx, len(lines)):
        line = lines[idx]
        opens = line.count("{")
        closes = line.count("}")
        if opens > 0:
            saw_open = True
        depth += opens - closes
        if saw_open and depth <= 0:
            return idx + 1
    return start_idx + 1


def _format_py_func_sig(node: ast.FunctionDef | ast.AsyncFunctionDef, prefix: str = "") -> str:
    kw = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    try:
        args_str = ast.unparse(node.args)
    except Exception:
        args_str = "..."
    ret = ""
    if node.returns is not None:
        try:
            ret = f" -> {ast.unparse(node.returns)}"
        except Exception:
            ret = ""
    sig = f"{kw} {prefix}{node.name}({args_str}){ret}"
    return sig if len(sig) <= 140 else sig[:137] + "..."


def _extract_python_symbols(text: str) -> list[dict[str, Any]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    out: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(
                {
                    "kind": "function",
                    "name": node.name,
                    "signature": _format_py_func_sig(node),
                    "start_line": int(node.lineno),
                    "end_line": int(node.end_lineno or node.lineno),
                }
            )
        elif isinstance(node, ast.ClassDef):
            bases = []
            for b in node.bases:
                try:
                    bases.append(ast.unparse(b))
                except Exception:
                    pass
            base_s = f"({', '.join(bases)})" if bases else ""
            out.append(
                {
                    "kind": "class",
                    "name": node.name,
                    "signature": f"class {node.name}{base_s}",
                    "start_line": int(node.lineno),
                    "end_line": int(node.end_lineno or node.lineno),
                }
            )
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append(
                        {
                            "kind": "method",
                            "name": f"{node.name}.{item.name}",
                            "signature": _format_py_func_sig(item, prefix=f"{node.name}."),
                            "start_line": int(item.lineno),
                            "end_line": int(item.end_lineno or item.lineno),
                        }
                    )
    return out


def _extract_regex_symbols(ext: str, lines: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith(("//", "#", "/*", "*")):
            continue
        if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
            m = _JS_SYMBOL_RE.match(raw)
            if m:
                kind = m.group(1) or "function"
                name = m.group(2) or m.group(3) or ""
                end_line = _estimate_brace_end(lines, idx) if "{" in raw else idx + 1
                sig = line.rstrip("{").strip()
                out.append(
                    {
                        "kind": kind,
                        "name": name,
                        "signature": sig[:140],
                        "start_line": idx + 1,
                        "end_line": end_line,
                    }
                )
        elif ext == ".rs":
            m = _RUST_SYMBOL_RE.match(raw)
            if m:
                kind, name = m.group(1), m.group(2)
                end_line = _estimate_brace_end(lines, idx) if "{" in raw else idx + 1
                sig = line.rstrip("{").strip()
                out.append(
                    {
                        "kind": kind,
                        "name": name,
                        "signature": sig[:140],
                        "start_line": idx + 1,
                        "end_line": end_line,
                    }
                )
        elif ext == ".go":
            m = _GO_SYMBOL_RE.match(raw)
            if m:
                kind = m.group(1) or m.group(3) or "symbol"
                name = m.group(2) or m.group(4) or ""
                end_line = _estimate_brace_end(lines, idx) if "{" in raw else idx + 1
                sig = line.rstrip("{").strip()
                out.append(
                    {
                        "kind": kind,
                        "name": name,
                        "signature": sig[:140],
                        "start_line": idx + 1,
                        "end_line": end_line,
                    }
                )
        elif ext in (".ps1", ".psm1"):
            m = _PS1_SYMBOL_RE.match(raw)
            if m:
                name = m.group(1)
                end_line = _estimate_brace_end(lines, idx)
                sig = line.rstrip("{").strip()
                out.append(
                    {
                        "kind": "function",
                        "name": name,
                        "signature": sig[:140],
                        "start_line": idx + 1,
                        "end_line": end_line,
                    }
                )
    return out


def extract_symbols(path: Path, text: str) -> list[dict[str, Any]]:
    ext = path.suffix.lower()
    if ext == ".py":
        return _extract_python_symbols(text)
    return _extract_regex_symbols(ext, text.splitlines())


def _resolve_py_module(root: Path, base_dir: Path, mod_parts: list[str]) -> Path | None:
    if not mod_parts:
        return None
    for anchor in (base_dir, root, root / "src"):
        cand_py = anchor.joinpath(*mod_parts).with_suffix(".py")
        if cand_py.is_file():
            return cand_py.resolve()
        cand_pkg = anchor.joinpath(*mod_parts, "__init__.py")
        if cand_pkg.is_file():
            return cand_pkg.resolve()
    return None


def _extract_local_imports(root: Path, path: Path, text: str) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    ext = path.suffix.lower()

    def _add(p: Path | None) -> None:
        if p is None:
            return
        try:
            rp = p.resolve()
            rel = rp.relative_to(root)
        except ValueError:
            return
        if rp == path.resolve() or rp in seen or _is_ignored_rel(rel):
            return
        seen.add(rp)
        found.append(rp)

    if ext == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return found
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = [p for p in alias.name.split(".") if p]
                    _add(_resolve_py_module(root, path.parent, parts))
            elif isinstance(node, ast.ImportFrom):
                anchor = path.parent
                if node.level > 1:
                    for _ in range(node.level - 1):
                        anchor = anchor.parent
                mod_parts = [p for p in (node.module or "").split(".") if p]
                if mod_parts:
                    _add(_resolve_py_module(root, anchor, mod_parts))
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    sub_parts = mod_parts + [alias.name]
                    _add(_resolve_py_module(root, anchor, sub_parts))
    elif ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
        for m in _JS_IMPORT_RE.finditer(text):
            spec = m.group(1)
            base = (path.parent / spec)
            for suffix in ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
                cand = Path(str(base) + suffix)
                if cand.is_file():
                    _add(cand)
                    break
            else:
                for idx_name in ("index.ts", "index.tsx", "index.js", "index.jsx"):
                    cand = base / idx_name
                    if cand.is_file():
                        _add(cand)
                        break
    elif ext == ".rs":
        for line in text.splitlines():
            m = _RUST_MOD_RE.match(line)
            if m:
                name = m.group(1)
                for cand in (path.parent / f"{name}.rs", path.parent / name / "mod.rs"):
                    if cand.is_file():
                        _add(cand)
                        break
            u = _RUST_USE_RE.match(line)
            if u:
                name = u.group(1)
                for cand in (root / "src" / f"{name}.rs", root / "src" / name / "mod.rs"):
                    if cand.is_file():
                        _add(cand)
                        break
    return found


def _find_callers_rg(root: Path, terms: list[str], exclude: set[Path], limit: int) -> list[Path]:
    rg_bin = shutil.which("rg")
    if not rg_bin or not terms or limit <= 0:
        return []
    cmd = [rg_bin, "-l", "--fixed-strings", "--no-messages"]
    for d in sorted(IGNORED_DIRS):
        cmd.extend(["-g", f"!{d}/**"])
    for term in terms:
        cmd.extend(["-e", term])
    cmd.append(str(root))
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except Exception:
        return []
    hits: list[Path] = []
    for ln in (res.stdout or "").splitlines():
        p = Path(ln.strip())
        if not p.is_file():
            continue
        rp = p.resolve()
        try:
            rel = rp.relative_to(root)
        except ValueError:
            continue
        if rp in exclude or rp.suffix.lower() not in SOURCE_EXTS or _is_ignored_rel(rel):
            continue
        hits.append(rp)
        if len(hits) >= limit:
            break
    return hits


def _find_callers_python(root: Path, terms: list[str], exclude: set[Path], limit: int) -> list[Path]:
    if not terms or limit <= 0:
        return []
    patterns = [re.compile(rf"\b{re.escape(t)}\b") for t in terms]
    hits: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        for fname in sorted(filenames):
            p = Path(dirpath) / fname
            if p.suffix.lower() not in SOURCE_EXTS:
                continue
            rp = p.resolve()
            if rp in exclude:
                continue
            try:
                rel = rp.relative_to(root)
            except ValueError:
                continue
            if _is_ignored_rel(rel):
                continue
            try:
                if rp.stat().st_size > MAX_SCAN_BYTES:
                    continue
                content = rp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(pat.search(content) for pat in patterns):
                hits.append(rp)
                if len(hits) >= limit:
                    return hits
    return hits


def _symbol_matches(sym_name: str, wanted: set[str]) -> bool:
    if sym_name in wanted:
        return True
    if "." in sym_name and sym_name.rsplit(".", 1)[-1] in wanted:
        return True
    return False


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET_LESSON_RE = re.compile(r"^\s*[-*]\s+\[applies_to:\s*([^\]]+)\]\s*(.+?)\s*$", re.IGNORECASE)
_APPLIES_TO_LINE_RE = re.compile(r"^\s*(?:[-*]\s*)?applies_to\s*:\s*(.+?)\s*$", re.IGNORECASE)


def _resolve_brain_root(explicit: str | Path | None = None) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(str(explicit)).expanduser().resolve()
    env_root = os.environ.get("ORCA_BRAIN_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    if DEFAULT_COS_CONFIG.is_file():
        try:
            cos_cfg = json.loads(DEFAULT_COS_CONFIG.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(cos_cfg, dict):
                cand = cos_cfg.get("vault") or cos_cfg.get("brain_root")
                if cand and str(cand).strip():
                    return Path(str(cand)).expanduser().resolve()
        except Exception:
            pass
    return DEFAULT_BRAIN_ROOT.resolve()


def _strip_yaml_quotes(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1].strip()
    return s


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse top YAML frontmatter with stdlib only (no PyYAML)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx = -1
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            end_idx = i
            break
    if end_idx < 0:
        return {}, text

    fm: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw in lines[1:end_idx]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if current_list_key and re.match(r"^\s*-\s+", raw):
            item = re.sub(r"^\s*-\s+", "", raw).strip()
            item = re.sub(r"\s+#.*$", "", item).strip()
            fm.setdefault(current_list_key, []).append(_strip_yaml_quotes(item))
            continue
        current_list_key = None
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", stripped)
        if not m:
            continue
        key = m.group(1).lower()
        val = m.group(2).strip()
        # Strip inline comment when not quoted
        if val and val[0] not in ('"', "'"):
            val = re.sub(r"\s+#.*$", "", val).strip()
        if not val:
            fm[key] = []
            current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            if not inner:
                fm[key] = []
            else:
                fm[key] = [_strip_yaml_quotes(x) for x in inner.split(",") if x.strip()]
        else:
            fm[key] = _strip_yaml_quotes(val)

    body = "\n".join(lines[end_idx + 1 :])
    return fm, body


def _slugify_heading(title: str) -> str:
    s = title.strip().lower()
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"[^\w\s-]", "", s, flags=re.UNICODE)
    s = re.sub(r"[\s_]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s


def _slice_heading_section(body: str, anchor: str) -> str | None:
    target_slug = _slugify_heading(anchor)
    if not target_slug:
        return None
    lines = body.splitlines()
    start_idx = -1
    matched_level = 0
    for idx, ln in enumerate(lines):
        m = _HEADING_RE.match(ln)
        if not m:
            continue
        level = len(m.group(1))
        slug = _slugify_heading(m.group(2))
        if slug == target_slug:
            start_idx = idx
            matched_level = level
            break
    if start_idx < 0:
        return None
    end_idx = len(lines)
    for idx in range(start_idx + 1, len(lines)):
        m = _HEADING_RE.match(lines[idx])
        if m and len(m.group(1)) <= matched_level:
            end_idx = idx
            break
    return "\n".join(lines[start_idx:end_idx]).strip()


def _build_l1_card(fm: dict[str, Any], max_card_chars: int = DEFAULT_L1_CARD_CHARS) -> str:
    parts: list[str] = []
    summary = fm.get("summary") or fm.get("tldr")
    if isinstance(summary, list):
        summary = "; ".join(str(x) for x in summary if str(x).strip())
    if summary and str(summary).strip():
        parts.append(f"tldr: {str(summary).strip()}")
    inv = fm.get("invariants")
    if isinstance(inv, list):
        inv_s = "; ".join(str(x) for x in inv if str(x).strip())
    elif inv:
        inv_s = str(inv).strip()
    else:
        inv_s = ""
    if inv_s:
        parts.append(f"invariants: {inv_s}")
    card = "\n".join(parts) if parts else "(no summary/invariants in frontmatter)"
    if len(card) > max_card_chars:
        card = card[: max(0, max_card_chars - 3)].rstrip() + "..."
    return card


def _index_brain_notes(brain_root: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    """Scan brain_root read-only, skipping excluded dirs, returning (by_id_lower, by_rel_posix)."""
    by_id: dict[str, Path] = {}
    by_rel: dict[str, Path] = {}
    if not brain_root.is_dir():
        return by_id, by_rel
    for dirpath, dirnames, filenames in os.walk(brain_root):
        dirnames[:] = sorted(d for d in dirnames if d not in BRAIN_SKIP_DIRS)
        for fname in sorted(filenames):
            if not fname.lower().endswith(".md"):
                continue
            p = Path(dirpath) / fname
            try:
                rp = p.resolve()
                rel = rp.relative_to(brain_root)
            except (OSError, ValueError):
                continue
            if any(part in BRAIN_SKIP_DIRS for part in rel.parts) or is_sensitive_path(rel):
                continue
            rel_posix = rel.as_posix()
            by_rel[rel_posix.lower()] = rp
            try:
                if rp.stat().st_size > MAX_SCAN_BYTES:
                    continue
                head_text = rp.read_text(encoding="utf-8", errors="ignore")[:8192]
            except OSError:
                continue
            fm, _ = _parse_frontmatter(head_text)
            note_id = fm.get("id")
            if isinstance(note_id, str) and note_id.strip():
                by_id.setdefault(note_id.strip().lower(), rp)
    return by_id, by_rel


def resolve_brain_refs(
    brain_refs: list[str] | None,
    brain_root: str | Path | None = None,
    track_mode: str = "zdr",
    max_brain_chars: int = DEFAULT_MAX_BRAIN_CHARS,
) -> tuple[list[dict[str, Any]], list[str]]:
    refs = [str(r).strip() for r in (brain_refs or []) if str(r).strip()]
    if not refs:
        return [], []
    root = _resolve_brain_root(brain_root)
    mode = (track_mode or "zdr").strip().lower()
    budget = DEFAULT_MAX_BRAIN_CHARS if max_brain_chars is None else int(max_brain_chars)
    by_id, by_rel = _index_brain_notes(root)

    resolved_entries: list[dict[str, Any]] = []
    skipped: list[str] = []
    used_chars = 0

    for raw_ref in refs:
        ref = raw_ref
        if ref.lower().startswith("brain:"):
            ref = ref[6:].strip()
        if not ref:
            continue
        if "#" in ref:
            target_key, anchor = ref.split("#", 1)
            target_key = target_key.strip()
            anchor = anchor.strip()
        else:
            target_key, anchor = ref.strip(), ""

        norm_key = target_key.replace("\\", "/").lstrip("./")
        if ".." in Path(norm_key).parts:
            skipped.append(f"{raw_ref} (path_traversal)")
            continue

        # Direct path check first to catch explicitly denied dirs like profile/, staging/, raw/
        direct_parts = [pt for pt in norm_key.split("/") if pt]
        if any(pt in BRAIN_SKIP_DIRS for pt in direct_parts):
            skipped.append(f"{raw_ref} (denied_dir)")
            continue

        note_path: Path | None = by_id.get(norm_key.lower()) or by_rel.get(norm_key.lower())
        if note_path is None and not norm_key.lower().endswith(".md"):
            note_path = by_rel.get(f"{norm_key.lower()}.md")
        if note_path is None:
            cand = (root / norm_key)
            if not cand.is_file() and not norm_key.lower().endswith(".md"):
                cand = root / f"{norm_key}.md"
            if cand.is_file():
                try:
                    rp = cand.resolve()
                    rel_check = rp.relative_to(root)
                    if any(pt in BRAIN_SKIP_DIRS for pt in rel_check.parts) or is_sensitive_path(rel_check):
                        skipped.append(f"{raw_ref} (denied_path)")
                        continue
                    note_path = rp
                except ValueError:
                    skipped.append(f"{raw_ref} (outside_brain_root)")
                    continue
        if note_path is None:
            skipped.append(f"{raw_ref} (not_found)")
            continue

        try:
            rel_posix = note_path.resolve().relative_to(root).as_posix()
            text = note_path.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            skipped.append(f"{raw_ref} (unreadable)")
            continue

        fm, body = _parse_frontmatter(text)
        status = str(fm.get("status") or "").strip().lower()
        review = str(fm.get("review") or "").strip().lower()
        track = str(fm.get("track") or "zdr").strip().lower()

        if status in BRAIN_DENY_STATUSES:
            skipped.append(f"{raw_ref} (status:{status})")
            continue
        if review in BRAIN_DENY_REVIEWS:
            skipped.append(f"{raw_ref} (review:{review})")
            continue
        if mode == "open" and track != "open":
            skipped.append(f"{raw_ref} (track:{track})")
            continue

        header_ref = f"brain:{target_key}#{anchor}" if anchor else f"brain:{target_key}"
        if anchor:
            content = _slice_heading_section(body, anchor)
            if content is None:
                skipped.append(f"{raw_ref} (anchor_not_found)")
                continue
        else:
            content = _build_l1_card(fm, DEFAULT_L1_CARD_CHARS)

        block_text = f"[{header_ref}]\n{content}"
        if budget > 0 and used_chars + len(block_text) > budget:
            rem = budget - used_chars
            if rem <= len(header_ref) + 12:
                skipped.append(f"{raw_ref} (budget_exceeded)")
                continue
            marker = "\n... [brain truncated]"
            keep = max(0, rem - len(marker))
            block_text = block_text[:keep].rstrip() + marker
            content = block_text[len(f"[{header_ref}]\n") :]

        used_chars += len(block_text) + 1
        resolved_entries.append(
            {
                "ref": header_ref,
                "path": rel_posix,
                "anchor": anchor or None,
                "track": track,
                "content": content,
            }
        )

    return resolved_entries, skipped


def _glob_specificity(pattern: str) -> tuple[int, int, int]:
    """Higher tuple = more specific glob (specific > wildcard)."""
    p = pattern.strip().replace("\\", "/").lstrip("./")
    if p in ("*", "**", "**/*"):
        return (0, 0, 0)
    wildcard_count = p.count("*") + p.count("?")
    has_wildcard = 1 if wildcard_count == 0 else 0
    literal_len = len(re.sub(r"[*?\[\]]", "", p))
    return (1 + has_wildcard, -wildcard_count, literal_len)


def _glob_matches_path(pattern: str, rel_posix: str) -> bool:
    pat = pattern.strip().replace("\\", "/").lstrip("./")
    path = rel_posix.strip().replace("\\", "/").lstrip("./")
    if not pat or not path:
        return False
    if pat in ("*", "**", "**/*"):
        return True
    if "/" not in pat:
        return fnmatch.fnmatchcase(path, pat) or fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pat)
    if fnmatch.fnmatchcase(path, pat):
        return True
    if "**/" in pat:
        collapsed = pat.replace("**/", "")
        if fnmatch.fnmatchcase(path, collapsed):
            return True
    return False


def _parse_lessons_file(path: Path, display_name: str) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    lessons: list[dict[str, Any]] = []
    idx = 0
    while idx < len(lines):
        ln = lines[idx]
        mb = _BULLET_LESSON_RE.match(ln)
        if mb:
            globs = [g.strip() for g in mb.group(1).split(",") if g.strip()]
            text = mb.group(2).strip()
            if globs and text:
                lessons.append({"globs": globs, "text": text, "file": display_name, "line": idx + 1})
            idx += 1
            continue

        mh = _HEADING_RE.match(ln)
        if mh and len(mh.group(1)) == 3:
            title = mh.group(2).strip()
            sec_line = idx + 1
            j = idx + 1
            globs: list[str] = []
            body_lines: list[str] = []
            while j < len(lines):
                nxt = lines[j]
                mn = _HEADING_RE.match(nxt)
                if mn and len(mn.group(1)) <= 3:
                    break
                if not globs:
                    ma = _APPLIES_TO_LINE_RE.match(nxt)
                    if ma:
                        raw_g = ma.group(1).strip()
                        if raw_g.startswith("[") and raw_g.endswith("]"):
                            raw_g = raw_g[1:-1]
                        globs = [_strip_yaml_quotes(g) for g in raw_g.split(",") if g.strip()]
                        j += 1
                        continue
                if nxt.strip():
                    body_lines.append(nxt.strip())
                j += 1
            if globs:
                summary = f"{title}: " + " ".join(body_lines) if body_lines else title
                lessons.append({"globs": globs, "text": summary, "file": display_name, "line": sec_line})
            idx = j
            continue

        idx += 1
    return lessons


def extract_matched_lessons(
    cwd: Path,
    lessons_paths: list[str] | None = None,
    include_lessons: bool = False,
    match_paths: list[str] | None = None,
    max_lessons: int = DEFAULT_MAX_LESSONS,
    max_lessons_chars: int = DEFAULT_MAX_LESSONS_CHARS,
) -> tuple[list[dict[str, Any]], list[str]]:
    raw_paths = [str(p).strip() for p in (lessons_paths or []) if str(p).strip()]
    if not raw_paths and not include_lessons:
        return [], []
    if not raw_paths and include_lessons:
        raw_paths = ["REVIEW.md"]

    norm_targets = [
        str(p).strip().replace("\\", "/").lstrip("./").rstrip("/")
        for p in (match_paths or [])
        if str(p).strip()
    ]
    if not norm_targets:
        return [], []

    cap_count = DEFAULT_MAX_LESSONS if max_lessons is None else max(0, int(max_lessons))
    cap_chars = DEFAULT_MAX_LESSONS_CHARS if max_lessons_chars is None else max(0, int(max_lessons_chars))
    if cap_count == 0:
        return [], []

    skipped_sensitive: list[str] = []
    candidates: list[tuple[tuple[int, int, int], int, dict[str, Any]]] = []
    order = 0

    for raw_lp in raw_paths:
        cand = Path(raw_lp)
        if not cand.is_absolute():
            cand = cwd / cand
        if is_sensitive_path(cand):
            skipped_sensitive.append(raw_lp)
            continue
        if not cand.is_file():
            continue
        try:
            display = cand.resolve().relative_to(cwd.resolve()).as_posix()
        except ValueError:
            display = cand.name
        for item in _parse_lessons_file(cand, display):
            best_spec: tuple[int, int, int] | None = None
            for g in item["globs"]:
                if any(_glob_matches_path(g, mp) for mp in norm_targets):
                    spec = _glob_specificity(g)
                    if best_spec is None or spec > best_spec:
                        best_spec = spec
            if best_spec is not None:
                candidates.append((best_spec, order, item))
                order += 1

    candidates.sort(key=lambda x: (-x[0][0], -x[0][1], -x[0][2], x[1]))

    selected: list[dict[str, Any]] = []
    used_chars = 0
    for _spec, _ord, item in candidates:
        if len(selected) >= cap_count:
            break
        rendered = f"- [{item['file']}:L{item['line']}] {item['text']}"
        if cap_chars > 0 and used_chars + len(rendered) > cap_chars:
            rem = cap_chars - used_chars
            if rem <= len(f"- [{item['file']}:L{item['line']}] ") + 10:
                break
            rendered = rendered[: max(0, rem - 3)].rstrip() + "..."
            item = dict(item, text=rendered.split("] ", 1)[-1])
        used_chars += len(rendered) + 1
        selected.append(item)
    return selected, skipped_sensitive


def format_context_pack(
    pack: dict[str, Any],
    max_chars: int = DEFAULT_MAX_CHARS,
) -> tuple[str, bool]:
    lines: list[str] = [f"CONTEXT_PACK cwd={pack.get('cwd', '')}"]
    skipped = pack.get("skipped_sensitive") or []
    if skipped:
        lines.append("SKIPPED_SENSITIVE " + ", ".join(skipped))
    skipped_brain = pack.get("skipped_brain") or []
    if skipped_brain:
        lines.append("SKIPPED_BRAIN " + ", ".join(skipped_brain))

    for t in pack.get("targets") or []:
        lines.append(f"TARGET {t['path']} ({t['lines']}L)")
        syms = t.get("symbols") or []
        if not syms:
            lines.append("  (no symbols extracted)")
        for s in syms:
            lines.append(f"  L{s['start_line']}-L{s['end_line']} {s['signature']}")
        for sn in t.get("snippets") or []:
            lines.append(f"  SNIPPET {t['path']}:L{sn['start_line']}-L{sn['end_line']} ({sn['symbol']})")
            for code_ln in sn["code"].splitlines():
                lines.append(f"    {code_ln}")

    for r in pack.get("related") or []:
        lines.append(f"RELATED {r['path']} [{r['relation']}] ({r['lines']}L)")
        syms = r.get("symbols") or []
        if not syms:
            lines.append("  (no symbols extracted)")
        for s in syms:
            lines.append(f"  L{s['start_line']}-L{s['end_line']} {s['signature']}")

    brain_entries = pack.get("brain") or []
    if brain_entries:
        lines.append("[BRAIN_REFS]")
        for b in brain_entries:
            lines.append(f"[{b['ref']}]")
            lines.append(b["content"])

    lessons = pack.get("lessons") or []
    if lessons:
        lines.append("[LESSONS_MATCHED]")
        for lsn in lessons:
            lines.append(f"- [{lsn['file']}:L{lsn['line']}] {lsn['text']}")

    full_text = "\n".join(lines)
    if max_chars > 0 and len(full_text) > max_chars:
        marker = "\n... [truncated]"
        cut = max(0, max_chars - len(marker))
        return full_text[:cut].rstrip() + marker, True
    return full_text, False


def build_context_pack(
    cwd: str | Path,
    targets: list[str] | None = None,
    symbols: list[str] | None = None,
    max_related: int = DEFAULT_MAX_RELATED,
    max_chars: int = DEFAULT_MAX_CHARS,
    include_snippets: bool = False,
    brain_refs: list[str] | None = None,
    brain_root: str | Path | None = None,
    track_mode: str = "zdr",
    max_brain_chars: int | None = DEFAULT_MAX_BRAIN_CHARS,
    lessons_paths: list[str] | None = None,
    include_lessons: bool = False,
    match_paths: list[str] | None = None,
    max_lessons: int | None = DEFAULT_MAX_LESSONS,
    max_lessons_chars: int | None = DEFAULT_MAX_LESSONS_CHARS,
) -> dict[str, Any]:
    root = Path(cwd).expanduser().resolve()
    wanted_symbols = {s.strip() for s in (symbols or []) if s and s.strip()}

    target_entries: list[dict[str, Any]] = []
    target_paths: list[Path] = []
    skipped_sensitive: list[str] = []
    import_candidates: list[Path] = []
    seen_targets: set[Path] = set()

    for raw_t in (targets or []):
        if not raw_t or not str(raw_t).strip():
            continue
        cand = Path(str(raw_t))
        if not cand.is_absolute():
            cand = root / cand
        resolved = cand.resolve()
        try:
            rel = resolved.relative_to(root)
        except ValueError:
            skipped_sensitive.append(str(raw_t))
            continue
        if is_sensitive_path(rel):
            skipped_sensitive.append(rel.as_posix())
            continue
        if resolved in seen_targets or not resolved.is_file():
            continue
        seen_targets.add(resolved)
        target_paths.append(resolved)

        text = resolved.read_text(encoding="utf-8", errors="replace")
        file_lines = text.splitlines()
        extracted = extract_symbols(resolved, text)
        if wanted_symbols:
            matched = [s for s in extracted if _symbol_matches(s["name"], wanted_symbols)]
            others = [s for s in extracted if not _symbol_matches(s["name"], wanted_symbols)]
            extracted = matched + others

        snippets: list[dict[str, Any]] = []
        if include_snippets and wanted_symbols:
            for sym in extracted:
                if _symbol_matches(sym["name"], wanted_symbols):
                    s_ln = max(1, int(sym["start_line"]))
                    e_ln = min(len(file_lines), int(sym["end_line"]))
                    if e_ln - s_ln + 1 > MAX_SNIPPET_LINES:
                        e_ln = s_ln + MAX_SNIPPET_LINES - 1
                    snippets.append(
                        {
                            "symbol": sym["name"],
                            "start_line": s_ln,
                            "end_line": e_ln,
                            "code": "\n".join(file_lines[s_ln - 1 : e_ln]),
                        }
                    )

        target_entries.append(
            {
                "path": rel.as_posix(),
                "lines": len(file_lines),
                "symbols": extracted,
                "snippets": snippets,
            }
        )
        for imp in _extract_local_imports(root, resolved, text):
            if imp not in import_candidates:
                import_candidates.append(imp)

    exclude_set = set(target_paths)
    related_paths: list[tuple[Path, str]] = []
    seen_related: set[Path] = set()

    for imp in import_candidates:
        if len(related_paths) >= max_related:
            break
        if imp in exclude_set or imp in seen_related:
            continue
        seen_related.add(imp)
        related_paths.append((imp, "import"))

    remaining = max(0, max_related - len(related_paths))
    if remaining > 0 and target_entries:
        search_terms: list[str] = sorted(wanted_symbols)
        if not search_terms:
            for tp in target_paths:
                if len(tp.stem) >= 3 and tp.stem != "__init__":
                    search_terms.append(tp.stem)
            for te in target_entries:
                for sym in te["symbols"]:
                    short_name = sym["name"].rsplit(".", 1)[-1]
                    if len(short_name) >= 3 and not short_name.startswith("_"):
                        if short_name not in search_terms:
                            search_terms.append(short_name)
                    if len(search_terms) >= 6:
                        break
        caller_exclude = exclude_set | seen_related
        caller_hits = _find_callers_rg(root, search_terms, caller_exclude, remaining)
        if not caller_hits and not shutil.which("rg"):
            caller_hits = _find_callers_python(root, search_terms, caller_exclude, remaining)
        for ch in caller_hits:
            if ch not in seen_related and ch not in exclude_set:
                seen_related.add(ch)
                related_paths.append((ch, "caller"))

    related_entries: list[dict[str, Any]] = []
    for rp, rel_kind in related_paths[:max_related]:
        try:
            text = rp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        related_entries.append(
            {
                "path": _norm_rel(rp, root),
                "relation": rel_kind,
                "lines": len(text.splitlines()),
                "symbols": extract_symbols(rp, text),
            }
        )

    brain_entries, skipped_brain = resolve_brain_refs(
        brain_refs=brain_refs,
        brain_root=brain_root,
        track_mode=track_mode,
        max_brain_chars=DEFAULT_MAX_BRAIN_CHARS if max_brain_chars is None else int(max_brain_chars),
    )

    effective_match_paths = list(match_paths) if match_paths else [str(t) for t in (targets or []) if str(t).strip()]
    lessons_entries, lessons_skipped_sensitive = extract_matched_lessons(
        cwd=root,
        lessons_paths=lessons_paths,
        include_lessons=include_lessons,
        match_paths=effective_match_paths,
        max_lessons=DEFAULT_MAX_LESSONS if max_lessons is None else int(max_lessons),
        max_lessons_chars=DEFAULT_MAX_LESSONS_CHARS if max_lessons_chars is None else int(max_lessons_chars),
    )
    skipped_sensitive.extend(lessons_skipped_sensitive)

    pack: dict[str, Any] = {
        "cwd": str(root),
        "targets": target_entries,
        "related": related_entries,
        "brain": brain_entries,
        "skipped_brain": skipped_brain,
        "lessons": lessons_entries,
        "skipped_sensitive": skipped_sensitive,
        "truncated": False,
        "rendered_text": "",
    }
    rendered, truncated = format_context_pack(pack, max_chars=max_chars)
    pack["rendered_text"] = rendered
    pack["truncated"] = truncated
    return pack


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Lightweight context packer for Orca workers")
    p.add_argument("--cwd", default=".", help="Repository root directory")
    p.add_argument("--target", action="append", default=[], help="Target file path relative to cwd (repeatable)")
    p.add_argument("--symbol", action="append", default=[], help="Optional symbol name to focus/trace (repeatable)")
    p.add_argument("--max-related", type=int, default=DEFAULT_MAX_RELATED, help="Max related files to include")
    p.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS, help="Max rendered text characters")
    p.add_argument("--include-snippets", action="store_true", help="Include code snippets for matched --symbol ranges")
    p.add_argument("--brain-ref", action="append", default=[], help="Second Brain pointer: brain:<id|relpath>[#<heading>]")
    p.add_argument("--brain-root", default=None, help="Override Second Brain root directory")
    p.add_argument("--track-mode", choices=("zdr", "open"), default="zdr", help="Security track mode for brain notes")
    p.add_argument("--max-brain-chars", type=int, default=DEFAULT_MAX_BRAIN_CHARS, help="Max rendered brain characters")
    p.add_argument("--lessons-path", action="append", default=[], help="Lessons markdown file path (repeatable)")
    p.add_argument("--include-lessons", action="store_true", help="Include matched lessons from default REVIEW.md")
    p.add_argument("--match-path", action="append", default=[], help="Path to match lessons applies_to globs against")
    p.add_argument("--max-lessons", type=int, default=DEFAULT_MAX_LESSONS, help="Max matched lessons")
    p.add_argument("--max-lessons-chars", type=int, default=DEFAULT_MAX_LESSONS_CHARS, help="Max lessons characters")
    p.add_argument("--format", choices=("text", "json"), default="text", help="Output format")
    p.add_argument("--out", default=None, help="Optional output file path")
    args = p.parse_args(argv)
    if not args.target and not args.brain_ref and not args.lessons_path and not args.include_lessons:
        p.error("at least one of --target, --brain-ref, --lessons-path, or --include-lessons is required")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    pack = build_context_pack(
        cwd=args.cwd,
        targets=args.target,
        symbols=args.symbol or None,
        max_related=args.max_related,
        max_chars=args.max_chars,
        include_snippets=args.include_snippets,
        brain_refs=args.brain_ref or None,
        brain_root=args.brain_root,
        track_mode=args.track_mode,
        max_brain_chars=args.max_brain_chars,
        lessons_paths=args.lessons_path or None,
        include_lessons=args.include_lessons,
        match_paths=args.match_path or None,
        max_lessons=args.max_lessons,
        max_lessons_chars=args.max_lessons_chars,
    )
    rendered = (
        json.dumps(pack, ensure_ascii=False, indent=2)
        if args.format == "json"
        else pack["rendered_text"]
    )
    if args.out:
        Path(args.out).write_text(rendered, encoding="utf-8")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
