"""Allowlist, DLP sensitivity validation, and OpenRouter quota guard."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .contract import contract_text

ALLOWED_MODELS = {
    "litellm-free/worker-flint",
    "litellm-free/worker-glm",
    "litellm-free/worker-vision",
    "litellm-free/worker-vision-lite",
    "litellm-free/worker-open",
    "litellm-free/worker-open-vision",
}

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

ZDR_ONLY_PATHS_FILE = Path(r"D:\Orca\orca-tools\zdr-only-paths.txt")
QUOTA_SCRIPT = r"D:\Orca\orca-tools\check-openrouter-quota.ps1"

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
    r"(?:^|[\\/\"'`\s])(?:\.env(?:\.(?!example\b|sample\b|template\b)[A-Za-z0-9_.-]+)?|"
    r"[^\\/\"'`\s]+\.(?:pem|key|p12|pfx)|id_rsa(?:\.pub)?|id_ed25519(?:\.pub)?|"
    r"credentials(?:[._-][A-Za-z0-9_-]+)?\.json|"
    r"secrets?(?:[._-][A-Za-z0-9_-]+)?\.(?:json|ya?ml|toml|env|txt))(?=$|[\s\"'`,;:\)])",
    re.IGNORECASE,
)

TEXT_SCAN_EXTS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".env", ".ps1", ".sh", ".bat", ".cmd",
    ".c", ".cpp", ".h", ".hpp", ".cs", ".java", ".go", ".rs", ".sql", ".xml", ".html", ".css",
}


def load_zdr_only_paths(zdr_only_paths_file: Path | None = None) -> list[Path]:
    src_file = ZDR_ONLY_PATHS_FILE if zdr_only_paths_file is None else zdr_only_paths_file
    raw_items: list[str] = []
    if src_file.exists():
        for line in src_file.read_text(encoding="utf-8", errors="ignore").splitlines():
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


def validate_tasks_sensitivity(
    tasks: list[dict[str, Any]],
    zdr_only_paths: list[Path] | None = None,
    zdr_only_paths_file: Path | None = None,
) -> dict[str, Any] | None:
    protected_paths = (
        load_zdr_only_paths(zdr_only_paths_file) if zdr_only_paths is None else zdr_only_paths
    )
    default_cwd = Path.cwd()

    for idx, t in enumerate(tasks):
        task_id = str(t.get("id") or f"task_{idx + 1}")
        model = str(t.get("model") or "litellm-free/worker-flint")
        fb = t.get("fallback_model")
        is_open = (model in OPEN_TRACK_MODELS) or (fb in OPEN_TRACK_MODELS)
        # `deny` may name a sensitive file in order to forbid it, so only its secrets are checked.
        prompt = f"{t.get('prompt') or ''}\n{contract_text(t, include_deny=False)}"

        hit_secret = _scan_text_for_secrets(f"{prompt}\n{contract_text(t)}")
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

        raw_files: list[str] = []
        for k in ("files", "file"):
            v = t.get(k)
            if isinstance(v, str) and v:
                raw_files.append(v)
            elif isinstance(v, list):
                raw_files.extend(str(x) for x in v if x)

        cwd_val = t.get("cwd") or t.get("workdir")
        cwd_path = Path(str(cwd_val)) if cwd_val else default_cwd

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


def check_quota(threshold: int, quota_script: str = QUOTA_SCRIPT) -> tuple[int, dict[str, Any]]:
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        quota_script,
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
