#!/usr/bin/env node
/**
 * Safe fail-closed temporary file quarantine utility.
 *
 * Moves (never permanently deletes) allowlisted temporary files/subfolders into
 * D:\Orca\orca-tools\_trash\<YYYYMMDD>\ and appends a JSONL audit record to
 * D:\Orca\orca-tools\logs\safe-trash.jsonl.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const HOME = os.homedir();
const TRASH_BASE = path.resolve("D:\\Orca\\orca-tools\\_trash");
const AUDIT_LOG = path.resolve("D:\\Orca\\orca-tools\\logs\\safe-trash.jsonl");
const EXPLICIT_DENY_ROOTS = [path.resolve("D:\\Orca\\workspaces\\Temp")];

const MAX_FILES = 100;
const MAX_BYTES = 50 * 1024 * 1024; // 50 MB

const STATIC_ALLOW_ROOTS = [
  path.resolve(HOME, "AppData", "Local", "Temp", "agent-tmp"),
  path.resolve(HOME, "AppData", "Roaming", "orca", "chat-scratch"),
  path.resolve(HOME, "AppData", "Roaming", "orca", "acp-temp"),
];
const AGY_SESSIONS_ROOT = path.resolve(HOME, "AppData", "Roaming", "orca", "agy-sessions");

const SAFE_SEGMENT_RE = /^[A-Za-z0-9._-]+$/;
const BLOCKED_ENV_RE = /^\.env(?:\..+)?$/i;
const BLOCKED_SECRETS_RE = /^secrets?(?:\..+)?$/i;

function normWin(p) {
  const resolved = path.resolve(p).replace(/[\\/]+$/, "");
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

function isStrictChild(candidate, root) {
  const nc = normWin(candidate);
  const nr = normWin(root);
  if (nc === nr) return false;
  const rel = path.relative(nr, nc);
  return rel !== "" && !rel.startsWith("..") && !path.isAbsolute(rel);
}

function isSameOrChild(candidate, root) {
  return normWin(candidate) === normWin(root) || isStrictChild(candidate, root);
}

function assertNotReparseOrSymlink(targetPath) {
  let lst;
  try {
    lst = fs.lstatSync(targetPath);
  } catch (err) {
    throw new Error(`Path does not exist or cannot be lstat'd: ${targetPath} (${err.code || err.message})`);
  }
  if (lst.isSymbolicLink()) {
    throw new Error(`Symlink rejected: ${targetPath}`);
  }
  let real;
  try {
    real = fs.realpathSync.native(targetPath);
  } catch (err) {
    throw new Error(`Failed to resolve native realpath: ${targetPath} (${err.code || err.message})`);
  }
  if (normWin(real) !== normWin(targetPath)) {
    throw new Error(`Reparse point / NTFS junction / symlink mismatch rejected: ${targetPath} -> ${real}`);
  }
  return lst;
}

function assertAncestorChainClean(rootPath, targetPath) {
  // Check root itself and every intermediate directory down to targetPath.
  assertNotReparseOrSymlink(rootPath);
  const rel = path.relative(rootPath, targetPath);
  if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) {
    throw new Error(`Target is not strictly inside allowlist root: ${targetPath}`);
  }
  const parts = rel.split(/[\\/]+/).filter(Boolean);
  let cur = rootPath;
  for (const part of parts) {
    if (part === "." || part === "..") {
      throw new Error(`Traversal segment rejected: ${targetPath}`);
    }
    cur = path.join(cur, part);
    assertNotReparseOrSymlink(cur);
  }
}

function matchAllowRoot(resolvedTarget) {
  for (const denied of EXPLICIT_DENY_ROOTS) {
    if (isSameOrChild(resolvedTarget, denied)) {
      throw new Error(`Explicitly excluded path rejected: ${resolvedTarget}`);
    }
  }

  for (const root of STATIC_ALLOW_ROOTS) {
    if (normWin(resolvedTarget) === normWin(root)) {
      throw new Error(`Cannot quarantine allowlist root itself: ${root}`);
    }
    if (isStrictChild(resolvedTarget, root)) {
      return { root, verifyAncestorsFrom: root };
    }
  }

  // Structural match: %USERPROFILE%\AppData\Roaming\orca\agy-sessions\<session>\brain\<conv>\scratch\<target...>
  if (isSameOrChild(resolvedTarget, AGY_SESSIONS_ROOT)) {
    const rel = path.relative(AGY_SESSIONS_ROOT, resolvedTarget);
    const parts = rel.split(/[\\/]+/).filter(Boolean);
    if (
      parts.length >= 4 &&
      SAFE_SEGMENT_RE.test(parts[0]) &&
      parts[1].toLowerCase() === "brain" &&
      SAFE_SEGMENT_RE.test(parts[2]) &&
      parts[3].toLowerCase() === "scratch"
    ) {
      const scratchRoot = path.join(AGY_SESSIONS_ROOT, parts[0], parts[1], parts[2], parts[3]);
      if (parts.length === 4 || normWin(resolvedTarget) === normWin(scratchRoot)) {
        throw new Error(`Cannot quarantine allowlist root itself: ${scratchRoot}`);
      }
      return { root: scratchRoot, verifyAncestorsFrom: AGY_SESSIONS_ROOT };
    }
  }

  throw new Error(`Path is outside hardcoded temp allowlist: ${resolvedTarget}`);
}

function assertNameAllowed(baseName, fullPath) {
  const low = baseName.toLowerCase();
  if (low === ".git") {
    throw new Error(`Blocked .git entry rejected: ${fullPath}`);
  }
  if (BLOCKED_ENV_RE.test(baseName)) {
    throw new Error(`Blocked .env file rejected: ${fullPath}`);
  }
  if (BLOCKED_SECRETS_RE.test(baseName)) {
    throw new Error(`Blocked secrets entry rejected: ${fullPath}`);
  }
}

function inspectAndCollect(targetPath) {
  const files = [];
  const dirs = [];
  let totalBytes = 0;

  function walk(curPath, isRootTarget) {
    const base = path.basename(curPath);
    assertNameAllowed(base, curPath);
    const lst = assertNotReparseOrSymlink(curPath);
    if (!isRootTarget && !isStrictChild(curPath, targetPath)) {
      throw new Error(`Descendant escapes target root: ${curPath}`);
    }
    if (lst.isFile()) {
      files.push({ src: curPath, size: lst.size });
      totalBytes += lst.size;
      if (files.length > MAX_FILES) {
        throw new Error(`File count limit exceeded (>${MAX_FILES}): ${targetPath}`);
      }
      if (totalBytes > MAX_BYTES) {
        throw new Error(`Total size limit exceeded (>${MAX_BYTES} bytes): ${targetPath}`);
      }
      return;
    }
    if (lst.isDirectory()) {
      dirs.push(curPath);
      const entries = fs.readdirSync(curPath);
      for (const entry of entries) {
        walk(path.join(curPath, entry), false);
      }
      return;
    }
    throw new Error(`Unsupported filesystem object type rejected: ${curPath}`);
  }

  walk(targetPath, true);
  return { files, dirs, totalBytes, isDir: dirs.length > 0 };
}

function validateRawArg(rawArg) {
  if (!rawArg || typeof rawArg !== "string") {
    throw new Error("Empty target path rejected.");
  }
  if (/[\0\r\n]/.test(rawArg)) {
    throw new Error(`Control character rejected in path: ${rawArg}`);
  }
  if (/[*?]/.test(rawArg)) {
    throw new Error(`Wildcard rejected in path: ${rawArg}`);
  }
  if (/^\\\\/.test(rawArg)) {
    throw new Error(`UNC/device path rejected: ${rawArg}`);
  }
  if (/(?:^|[\\/])\.\.(?:[\\/]|$)/.test(rawArg)) {
    throw new Error(`Path traversal (..) rejected: ${rawArg}`);
  }
  if (!path.isAbsolute(rawArg)) {
    throw new Error(`Relative path rejected (use an absolute allowlisted temp path): ${rawArg}`);
  }

  const resolved = path.resolve(rawArg);
  const { root, verifyAncestorsFrom } = matchAllowRoot(resolved);
  assertAncestorChainClean(verifyAncestorsFrom, resolved);
  const stats = inspectAndCollect(resolved);
  return { resolved, root, ...stats };
}

function formatDateYmd(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}${m}${d}`;
}

function formatTimeHms(date) {
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  const ss = String(date.getSeconds()).padStart(2, "0");
  return `${hh}${mm}${ss}`;
}

function safeBaseSlug(name) {
  const cleaned = name.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._-]+|[._-]+$/g, "");
  return (cleaned || "item").slice(0, 64);
}

function appendAudit(record) {
  fs.mkdirSync(path.dirname(AUDIT_LOG), { recursive: true });
  fs.appendFileSync(AUDIT_LOG, JSON.stringify(record) + "\n", { encoding: "utf8" });
}

function ensureCleanTrashDayDir(now) {
  fs.mkdirSync(TRASH_BASE, { recursive: true });
  assertNotReparseOrSymlink(TRASH_BASE);
  const dayDir = path.join(TRASH_BASE, formatDateYmd(now));
  fs.mkdirSync(dayDir, { recursive: true });
  assertNotReparseOrSymlink(dayDir);
  return dayDir;
}

function quarantineItem(plan, dryRun) {
  const now = new Date();
  const dayDir = dryRun ? path.join(TRASH_BASE, formatDateYmd(now)) : ensureCleanTrashDayDir(now);
  const rand = crypto.randomBytes(3).toString("hex");
  const dest = path.join(dayDir, `${formatTimeHms(now)}-${rand}-${safeBaseSlug(path.basename(plan.resolved))}`);

  if (dryRun) {
    return {
      source: plan.resolved,
      quarantine_path: dest,
      files: plan.files.length,
      bytes: plan.totalBytes,
      status: "dry_run",
    };
  }

  let movedVia = "rename";
  try {
    fs.renameSync(plan.resolved, dest);
  } catch (err) {
    if (err && err.code !== "EXDEV") {
      throw err;
    }
    movedVia = "copy_verify_unlink";
    if (plan.isDir) {
      fs.mkdirSync(dest, { recursive: false });
      for (const dirPath of plan.dirs) {
        const rel = path.relative(plan.resolved, dirPath);
        if (rel) {
          fs.mkdirSync(path.join(dest, rel), { recursive: true });
        }
      }
      for (const f of plan.files) {
        const lst = assertNotReparseOrSymlink(f.src);
        if (!lst.isFile()) throw new Error(`File changed type during move: ${f.src}`);
        const rel = path.relative(plan.resolved, f.src);
        const dstFile = path.join(dest, rel);
        fs.copyFileSync(f.src, dstFile, fs.constants.COPYFILE_EXCL);
        const dstStat = fs.lstatSync(dstFile);
        if (dstStat.size !== lst.size) {
          throw new Error(`Copy size verification failed for ${f.src}`);
        }
      }
      // Verified copy complete: remove source regular files and empty dirs bottom-up.
      for (const f of plan.files) {
        fs.unlinkSync(f.src);
      }
      for (const dirPath of [...plan.dirs].sort((a, b) => b.length - a.length)) {
        fs.rmdirSync(dirPath);
      }
    } else {
      const f = plan.files[0];
      const lst = assertNotReparseOrSymlink(f.src);
      if (!lst.isFile()) throw new Error(`File changed type during move: ${f.src}`);
      fs.copyFileSync(f.src, dest, fs.constants.COPYFILE_EXCL);
      const dstStat = fs.lstatSync(dest);
      if (dstStat.size !== lst.size) {
        throw new Error(`Copy size verification failed for ${f.src}`);
      }
      fs.unlinkSync(f.src);
    }
  }

  const record = {
    ts_iso: now.toISOString(),
    action: movedVia,
    source: plan.resolved,
    quarantine_path: dest,
    files: plan.files.length,
    bytes: plan.totalBytes,
    status: "quarantined",
  };
  appendAudit(record);
  return record;
}

function main() {
  const args = process.argv.slice(2);
  let dryRun = false;
  const targets = [];

  for (const a of args) {
    if (a === "--dry-run") {
      dryRun = true;
    } else if (a.startsWith("-")) {
      throw new Error(`Unsupported option rejected: ${a}`);
    } else {
      targets.push(a);
    }
  }

  if (targets.length === 0) {
    throw new Error("Usage: node D:\\Orca\\orca-tools\\safe-trash-temp.mjs [--dry-run] <absolute-temp-path> [...]");
  }

  // Validate ALL arguments fail-closed before touching the filesystem.
  const plans = targets.map((t) => validateRawArg(t));
  let aggregateFiles = 0;
  let aggregateBytes = 0;
  for (const p of plans) {
    aggregateFiles += p.files.length;
    aggregateBytes += p.totalBytes;
  }
  if (aggregateFiles > MAX_FILES) {
    throw new Error(`Combined file count limit exceeded (>${MAX_FILES}).`);
  }
  if (aggregateBytes > MAX_BYTES) {
    throw new Error(`Combined size limit exceeded (>${MAX_BYTES} bytes).`);
  }

  const results = plans.map((p) => quarantineItem(p, dryRun));
  process.stdout.write(JSON.stringify({ status: dryRun ? "dry_run" : "ok", items: results }) + "\n");
}

try {
  main();
} catch (err) {
  process.stderr.write(JSON.stringify({ status: "blocked", error: err instanceof Error ? err.message : String(err) }) + "\n");
  process.exit(1);
}
