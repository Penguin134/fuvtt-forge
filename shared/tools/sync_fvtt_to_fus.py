#!/usr/bin/env python3
"""Deterministic, idempotent unidirectional sync from archived `fuvtt-forge` builds to `<FUS_DEV_DIR>` (`ansur-dev`)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Callable
import zipfile

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from fuvtt_devtools.env_config import ConfigError, WorkspaceConfig, load_config  # noqa: E402
from fuvtt_devtools.packager import compute_file_sha256  # noqa: E402
from fuvtt_devtools.validator import SEMVER_RE, UTF8_BOM, check_zip_member_path  # noqa: E402


SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}\Z")
TEXT_LF_EXTENSIONS = frozenset({".gd", ".json", ".md", ".txt", ".cfg", ".tscn", ".tres"})
EXPORT_IDENTITY_VER_RE = re.compile(
    r'("fvtt_world_importer"[^\n]*?"version"[^\n]*?==\s*")'
    r'([0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z._-]+)?)'
    r'(")'
)
V070_FIXTURE_VER_RE = re.compile(
    r'\.replace\(\s*\'"version":\s*"([0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z._-]+)?)"\'\s*,'
)
LOG_ERROR_RE = re.compile(
    r"^(?:SCRIPT ERROR:|ERROR:|Unicode parsing error(?:[,:]|$)|FATAL:)"
    r"|^WARNING:.*(?:ObjectDB.*leaked at exit|resources still in use at exit)",
    re.MULTILINE,
)

PRECHECK_CASES: tuple[str, ...] = (
    "v070-fvtt-and-doors-headless",
    "v070-fvtt-and-doors-gpu",
    "v077-s5-storage-fvtt-audit",
    "v085-exit-fvtt",
    "legacy-migration-headless",
)


class SyncUpstreamError(RuntimeError):
    """Raised when any guard, parity check, git index check, or precheck test fails."""


@dataclass(frozen=True)
class SyncUpstreamReceipt:
    """Structured receipt emitted after `--precheck` or S1 sync succeeds."""

    mod_name: str
    plugin_id: str
    version: str
    sha256: str
    file_count: int
    mode: str
    fus_dev_dir: str
    branch: str
    changed_files: list[str] = field(default_factory=list)
    export_identity_replacements: int = 0
    v070_test_replacements: int = 0
    audit_pending_keys: list[str] = field(default_factory=list)
    precheck_cleaned: bool = False


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def _run_subprocess(
    cmd: list[str],
    *,
    cwd: Path,
    timeout: int = 600,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        shell=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _git_bytes(repo_dir: Path, args: list[str]) -> bytes:
    proc = _run_subprocess(["git", "-C", str(repo_dir), *args], cwd=repo_dir, timeout=120)
    if proc.returncode != 0:
        stderr_txt = proc.stderr.decode("utf-8", errors="replace").strip()
        stdout_txt = proc.stdout.decode("utf-8", errors="replace").strip()
        raise SyncUpstreamError(
            f"Git 命令失败 (exit={proc.returncode}): git {' '.join(args)}\n{stderr_txt or stdout_txt}"
        )
    return proc.stdout


def _git_text(repo_dir: Path, args: list[str]) -> str:
    return _git_bytes(repo_dir, args).decode("utf-8", errors="replace")


def _git_ref_exists(repo_dir: Path, ref_name: str) -> bool:
    proc = _run_subprocess(
        ["git", "-C", str(repo_dir), "show-ref", "--verify", "--quiet", ref_name],
        cwd=repo_dir,
        timeout=30,
    )
    return proc.returncode == 0


def _atomic_copy_file(src_path: Path, dst_path: Path) -> None:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.parent / f".{dst_path.name}.tmp.{os.getpid()}"
    if tmp_path.exists():
        tmp_path.unlink()
    try:
        shutil.copyfile(src_path, tmp_path)
        try:
            os.replace(tmp_path, dst_path)
        except PermissionError:
            shutil.copyfile(tmp_path, dst_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _remove_dir_tree(target: Path) -> None:
    if not target.exists():
        return
    try:
        shutil.rmtree(target)
        return
    except PermissionError:
        pass
    for dirpath, dirnames, filenames in os.walk(target, topdown=False, followlinks=False):
        dp = Path(dirpath)
        for fname in filenames:
            fpath = dp / fname
            try:
                fpath.chmod(0o666)
            except OSError:
                pass
            fpath.unlink(missing_ok=True)
        for dname in dirnames:
            try:
                (dp / dname).rmdir()
            except OSError:
                pass
    try:
        target.rmdir()
    except OSError:
        pass


def _resolve_source_dir(raw_source: str | Path, cfg: WorkspaceConfig) -> Path:
    cand = Path(raw_source).expanduser()
    if not cand.is_absolute() and not cand.exists():
        ws_cand = cfg.workspace_root / cand
        if ws_cand.exists():
            cand = ws_cand
    return cand.resolve()


def _validate_and_load_source(
    *,
    source_dir: Path,
    clean_mod: str,
    expected_plugin_id: str,
    expected_version: str,
    expected_sha256: str,
    cfg: WorkspaceConfig,
    allow_live_build: bool,
) -> tuple[Path, dict[str, bytes]]:
    live_build_mod_dir = (cfg.build_dir / clean_mod).resolve()
    if (
        source_dir == live_build_mod_dir or source_dir.is_relative_to(live_build_mod_dir)
    ) and not allow_live_build:
        raise SyncUpstreamError(
            f"拒绝直接使用实时构建目录 '{cfg.redact_path(source_dir)}'；"
            f"请使用归档目录（如 build/archive/{clean_mod}-v{expected_version}），或显式传入 --allow-live-build。"
        )

    if not source_dir.is_dir():
        raise SyncUpstreamError(f"归档源目录不存在：{source_dir}")

    manifest_path = source_dir / "build-manifest.json"
    zip_path = source_dir / f"{clean_mod}.zip"
    fup_path = source_dir / f"{clean_mod}.fup"
    for req_file in (manifest_path, zip_path, fup_path):
        if not req_file.is_file():
            raise SyncUpstreamError(f"归档源目录缺少必需文件：{req_file.name} ({source_dir})")

    try:
        build_manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SyncUpstreamError(f"读取 build-manifest.json 失败：{exc}") from exc
    if not isinstance(build_manifest, dict):
        raise SyncUpstreamError("build-manifest.json 顶层必须为 JSON Object。")

    if build_manifest.get("plugin_id") != expected_plugin_id:
        raise SyncUpstreamError(
            f"build-manifest.json plugin_id 不匹配：expected={expected_plugin_id!r}, got={build_manifest.get('plugin_id')!r}"
        )
    if build_manifest.get("version") != expected_version:
        raise SyncUpstreamError(
            f"build-manifest.json version 不匹配：expected={expected_version!r}, got={build_manifest.get('version')!r}"
        )

    manifest_sha = str(build_manifest.get("sha256") or "").strip().lower()
    zip_sha = compute_file_sha256(zip_path)
    fup_sha = compute_file_sha256(fup_path)
    if not (zip_sha == fup_sha == manifest_sha == expected_sha256):
        raise SyncUpstreamError(
            "SHA-256 四方一致性校验失败：\n"
            f"  --expected-sha256: {expected_sha256}\n"
            f"  build-manifest:    {manifest_sha}\n"
            f"  zip:               {zip_sha}\n"
            f"  fup:               {fup_sha}"
        )

    zip_entries: dict[str, bytes] = {}
    seen_lower: dict[str, str] = {}
    try:
        with zipfile.ZipFile(zip_path, mode="r") as zf:
            infos = zf.infolist()
            if len(infos) < 2:
                raise SyncUpstreamError(f"ZIP 条目过少 ({len(infos)})：{zip_path}")
            for info in infos:
                name = info.filename
                if name.endswith("/"):
                    raise SyncUpstreamError(f"ZIP 不允许包含目录条目：{name!r}")
                path_issues = check_zip_member_path(name)
                if path_issues:
                    raise SyncUpstreamError(f"ZIP 条目路径非法 {name!r}：{'; '.join(path_issues)}")
                if ((info.external_attr >> 16) & 0xF000) == 0xA000:
                    raise SyncUpstreamError(f"ZIP 拒绝符号链接条目：{name!r}")
                if name.lower().endswith(".uid"):
                    raise SyncUpstreamError(f"ZIP 不允许包含 .uid 侧车文件：{name!r}")
                folded = name.lower()
                if folded in seen_lower:
                    raise SyncUpstreamError(f"ZIP 大小写冲突条目：{seen_lower[folded]!r} vs {name!r}")
                seen_lower[folded] = name

                raw = zf.read(info)
                if Path(name).suffix.lower() in TEXT_LF_EXTENSIONS:
                    if raw.startswith(UTF8_BOM):
                        raise SyncUpstreamError(f"ZIP 文本条目包含 UTF-8 BOM：{name!r}")
                    if b"\r" in raw:
                        raise SyncUpstreamError(f"ZIP 文本条目包含 CRLF (\\r)，违反 FUS LF 约束：{name!r}")
                zip_entries[name] = raw
    except zipfile.BadZipFile as exc:
        raise SyncUpstreamError(f"ZIP 归档损坏 ({zip_path})：{exc}") from exc

    if "plugin.json" not in zip_entries:
        raise SyncUpstreamError("ZIP 内缺少 plugin.json。")

    plugin_json_bytes = zip_entries["plugin.json"]
    expected_literal = f'"version": "{expected_version}"'.encode("ascii")
    if expected_literal not in plugin_json_bytes:
        raise SyncUpstreamError(
            f"ZIP 内 plugin.json 字节缺少精确字面量 {expected_literal.decode('ascii')!r}（check_v070 降级夹具强依赖冒号后单空格）。"
        )
    try:
        parsed_pj = json.loads(plugin_json_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SyncUpstreamError(f"ZIP 内 plugin.json 解析失败：{exc}") from exc
    if parsed_pj.get("id") != expected_plugin_id or parsed_pj.get("version") != expected_version:
        raise SyncUpstreamError(
            f"ZIP 内 plugin.json 元数据不匹配：id={parsed_pj.get('id')!r}, version={parsed_pj.get('version')!r}"
        )

    return zip_path, zip_entries


def _verify_extracted_parity(dest_dir: Path, zip_entries: dict[str, bytes]) -> None:
    dir_files: dict[str, bytes] = {}
    for item in sorted(dest_dir.rglob("*"), key=lambda p: p.relative_to(dest_dir).as_posix()):
        if not item.is_file():
            continue
        rel = item.relative_to(dest_dir).as_posix()
        if rel.lower().endswith(".uid"):
            raise SyncUpstreamError(f"解压目录中出现不允许的 .uid 文件：{rel!r}")
        dir_files[rel] = item.read_bytes()

    if len(zip_entries) != len(dir_files) or set(zip_entries.keys()) != set(dir_files.keys()):
        missing = sorted(set(zip_entries.keys()) - set(dir_files.keys()))
        extra = sorted(set(dir_files.keys()) - set(zip_entries.keys()))
        raise SyncUpstreamError(
            f"playtest_bundle_export 对等性校验失败：zip={len(zip_entries)} dir={len(dir_files)} "
            f"missing={missing[:5]} extra={extra[:5]}"
        )

    for rel, expected_bytes in zip_entries.items():
        if dir_files[rel] != expected_bytes:
            raise SyncUpstreamError(f"playtest_bundle_export 逐字节校验失败：{rel!r}")


def _update_export_identity(path: Path, expected_version: str) -> tuple[bool, int]:
    if not path.is_file():
        raise SyncUpstreamError(f"缺少宿主文件：{path}")
    text = path.read_text(encoding="utf-8")
    matches = list(EXPORT_IDENTITY_VER_RE.finditer(text))
    if len(matches) != 1:
        raise SyncUpstreamError(
            f"{path.name} 中 fvtt_world_importer 版本断言匹配数量异常：expected=1, got={len(matches)}"
        )
    current_ver = matches[0].group(2)
    if current_ver == expected_version:
        return False, 1

    updated = EXPORT_IDENTITY_VER_RE.sub(
        lambda m: f"{m.group(1)}{expected_version}{m.group(3)}",
        text,
        count=1,
    )
    path.write_bytes(updated.replace("\r\n", "\n").encode("utf-8"))
    return True, 1


def _update_v070_test(path: Path, expected_version: str) -> tuple[bool, int]:
    if not path.is_file():
        raise SyncUpstreamError(f"缺少宿主测试文件：{path}")
    text = path.read_text(encoding="utf-8")

    count_033 = text.count("0.3.3")
    if count_033 > 0:
        if count_033 < 8:
            raise SyncUpstreamError(
                f"{path.name} 中 '0.3.3' 出现次数不足：expected>=8, got={count_033}"
            )
        updated = text.replace("0.3.3", expected_version)
        path.write_bytes(updated.replace("\r\n", "\n").encode("utf-8"))
        return True, count_033

    # Idempotent or subsequent version bump (e.g. 0.4.0 -> 0.4.0 or 0.4.0 -> 0.4.1)
    m = V070_FIXTURE_VER_RE.search(text)
    if m:
        prev_ver = m.group(1)
        if prev_ver == expected_version:
            count_cur = text.count(expected_version)
            if count_cur < 8:
                raise SyncUpstreamError(
                    f"{path.name} 中 {expected_version!r} 出现次数不足：expected>=8, got={count_cur}"
                )
            return False, count_cur
        count_prev = text.count(prev_ver)
        if count_prev < 8:
            raise SyncUpstreamError(
                f"{path.name} 中旧版本 {prev_ver!r} 出现次数不足：expected>=8, got={count_prev}"
            )
        updated = text.replace(prev_ver, expected_version)
        path.write_bytes(updated.replace("\r\n", "\n").encode("utf-8"))
        return True, count_prev

    raise SyncUpstreamError(f"{path.name} 中未找到可替换的 '0.3.3' 或已知版本夹具模式。")


def _default_l10n_runner(fus_dev_dir: Path, flag: str) -> tuple[int, str, str]:
    script_path = fus_dev_dir / "tools" / "update-ui-translations.py"
    if not script_path.is_file():
        raise SyncUpstreamError(f"缺少 FUS 本地化校验脚本：{script_path}")
    proc = _run_subprocess([sys.executable, str(script_path), flag], cwd=fus_dev_dir, timeout=120)
    return (
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )


def _default_precheck_test_runner(
    fus_dev_dir: Path,
    cfg: WorkspaceConfig,
    godot_bin: Path | str | None,
    expected_version: str,
) -> None:
    run_checks_ps1 = fus_dev_dir / "tools" / "run-checks.ps1"
    if not run_checks_ps1.is_file():
        raise SyncUpstreamError(f"缺少 FUS 测试脚本：{run_checks_ps1}")

    resolved_godot: str | None = None
    if godot_bin is not None and str(godot_bin).strip():
        resolved_godot = str(Path(godot_bin).expanduser().resolve())
    elif cfg.godot_bin is not None:
        resolved_godot = str(cfg.godot_bin.resolve())

    def _ps_quote(val: str) -> str:
        return "'" + val.replace("'", "''") + "'"

    cases_expr = "@(" + ",".join(_ps_quote(c) for c in PRECHECK_CASES) + ")"
    ps_script = f"$ErrorActionPreference = 'Stop'; & {_ps_quote(str(run_checks_ps1))} -Case {cases_expr}"
    if resolved_godot:
        ps_script += f" -GodotPath {_ps_quote(resolved_godot)}"
    ps_script += "; exit $LASTEXITCODE"

    ps_cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        ps_script,
    ]

    proc = _run_subprocess(ps_cmd, cwd=fus_dev_dir, timeout=1800)
    if proc.returncode != 0:
        out_txt = proc.stdout.decode("utf-8", errors="replace")
        err_txt = proc.stderr.decode("utf-8", errors="replace")
        raise SyncUpstreamError(
            f"FUS precheck run-checks.ps1 失败 (exit={proc.returncode}):\n{out_txt}\n{err_txt}"
        )

    if not resolved_godot:
        raise SyncUpstreamError(
            "未配置 GODOT_BIN 且未传入 --godot-bin，无法在 --precheck 模式下直接运行 check_v078_w4_chatfvtt.gd。"
        )
    godot_exe = Path(resolved_godot)
    if not godot_exe.is_file():
        raise SyncUpstreamError(f"找不到 Godot 可执行文件：{godot_exe}")

    w4_out = fus_dev_dir / "test-results" / f"precheck_w4_chatfvtt_{expected_version}_{os.getpid()}"
    if w4_out.exists():
        _remove_dir_tree(w4_out)
    w4_out.mkdir(parents=True, exist_ok=True)
    try:
        w4_cmd = [
            str(godot_exe),
            "--headless",
            "--path",
            str(fus_dev_dir),
            "--script",
            "res://tests/check_v078_w4_chatfvtt.gd",
            "--quit-after",
            "36000",
            "--",
            f"--test-output={w4_out}",
            "--suite-label=w4-chatfvtt",
        ]
        w4_proc = _run_subprocess(w4_cmd, cwd=fus_dev_dir, timeout=600)
        w4_stdout = w4_proc.stdout.decode("utf-8", errors="replace")
        w4_stderr = w4_proc.stderr.decode("utf-8", errors="replace")
        combined_log = f"{w4_stdout}\n{w4_stderr}"
        report_path = w4_out / "report.json"
        if w4_proc.returncode != 0 or LOG_ERROR_RE.search(combined_log) or not report_path.is_file():
            raise SyncUpstreamError(
                f"check_v078_w4_chatfvtt.gd 预检失败 (exit={w4_proc.returncode})：\n{combined_log[-3000:]}"
            )
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if report.get("failures"):
            raise SyncUpstreamError(
                f"check_v078_w4_chatfvtt.gd 存在失败断言：{report['failures']}"
            )
    finally:
        _remove_dir_tree(w4_out)


def _verify_git_index_parity(
    *,
    fus_dev_dir: Path,
    clean_mod: str,
    expected_plugin_id: str,
    expected_sha256: str,
    zip_entries: dict[str, bytes],
) -> None:
    index_zip_bytes = _git_bytes(fus_dev_dir, ["show", f":plugin_packages/{clean_mod}.zip"])
    index_zip_sha = hashlib.sha256(index_zip_bytes).hexdigest()
    if index_zip_sha != expected_sha256:
        raise SyncUpstreamError(
            f"Git index 中 plugin_packages/{clean_mod}.zip SHA-256 不匹配："
            f"expected={expected_sha256}, index={index_zip_sha}"
        )

    ls_out = _git_text(fus_dev_dir, ["ls-files", "--", f"plugin_packages/{expected_plugin_id}"])
    prefix = f"plugin_packages/{expected_plugin_id}/"
    indexed_rels = {
        line.strip()[len(prefix) :]
        for line in ls_out.splitlines()
        if line.strip().startswith(prefix)
    }
    if indexed_rels != set(zip_entries.keys()):
        raise SyncUpstreamError(
            f"Git index 中 {prefix} 文件集与 ZIP 不一致："
            f"index={len(indexed_rels)} vs zip={len(zip_entries)}"
        )

    for rel in sorted(zip_entries):
        indexed_bytes = _git_bytes(fus_dev_dir, ["show", f":{prefix}{rel}"])
        if indexed_bytes != zip_entries[rel]:
            raise SyncUpstreamError(f"Git index 字节校验失败：{prefix}{rel}")


def run_sync(
    *,
    mod_name: str = "fvtt-world-importer",
    expected_version: str = "0.4.0",
    expected_sha256: str,
    source: str | Path,
    precheck: bool = False,
    allow_dirty: bool = False,
    allow_live_build: bool = False,
    no_tests: bool = False,
    godot_bin: Path | str | None = None,
    config: WorkspaceConfig | None = None,
    l10n_runner: Callable[[Path, str], tuple[int, str, str]] | None = None,
    precheck_test_runner: Callable[[Path, WorkspaceConfig, Path | str | None, str], None] | None = None,
) -> SyncUpstreamReceipt:
    """Validate an archived plugin build and sync it deterministically into `<FUS_DEV_DIR>`."""
    cfg = config or load_config()
    clean_mod = mod_name.strip()
    if not clean_mod or "/" in clean_mod or "\\" in clean_mod or ".." in clean_mod:
        raise SyncUpstreamError(f"非法插件目录名：{mod_name!r}")
    expected_plugin_id = clean_mod.replace("-", "_")

    clean_version = expected_version.strip()
    if not SEMVER_RE.match(clean_version):
        raise SyncUpstreamError(f"非法的 --expected-version：{expected_version!r}")

    clean_sha = expected_sha256.strip().lower()
    if not SHA256_HEX_RE.match(clean_sha):
        raise SyncUpstreamError(f"--expected-sha256 必须为 64 位十六进制摘要，实际：{expected_sha256!r}")

    # 1. Path isolation & branch guard
    try:
        fus_dev_dir = cfg.resolve_fus_dev_dir()
        fus_repo_dir = cfg.resolve_fus_repo_dir()
    except ConfigError as exc:
        raise SyncUpstreamError(str(exc)) from exc

    resolved_dev = fus_dev_dir.resolve()
    resolved_repo = fus_repo_dir.resolve()
    if resolved_dev == resolved_repo or resolved_dev.is_relative_to(resolved_repo) or resolved_repo.is_relative_to(resolved_dev):
        raise SyncUpstreamError(
            f"路径隔离守卫拦截：FUS_DEV_DIR ({cfg.redact_path(resolved_dev)}) 不得与只读 FUS_REPO_DIR ({cfg.redact_path(resolved_repo)}) 重叠或相同。"
        )
    if not resolved_dev.is_dir() or not (resolved_dev / "project.godot").is_file() or not (resolved_dev / ".git").exists():
        raise SyncUpstreamError(
            f"FUS_DEV_DIR ({cfg.redact_path(resolved_dev)}) 必须为包含 project.godot 与 .git 的有效 FUS 仓库目录。"
        )

    current_branch = _git_text(resolved_dev, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    orig_commit = _git_text(resolved_dev, ["rev-parse", "HEAD"]).strip()
    if not precheck and current_branch != "ansur-dev":
        raise SyncUpstreamError(
            f"S1 同步要求 FUS_DEV_DIR 位于 'ansur-dev' 分支，当前分支为 {current_branch!r}。"
        )

    # 2. Clean worktree guard
    porcelain = _git_text(resolved_dev, ["status", "--porcelain"])
    if porcelain.strip() and not allow_dirty:
        raise SyncUpstreamError(
            f"FUS_DEV_DIR 工作树存在未提交改动（如需忽略请显式传入 --allow-dirty）：\n{porcelain.strip()}"
        )

    # 3-5. Source validation, 4-way SHA-256, literal version, zero \r
    source_dir = _resolve_source_dir(source, cfg)
    zip_path, zip_entries = _validate_and_load_source(
        source_dir=source_dir,
        clean_mod=clean_mod,
        expected_plugin_id=expected_plugin_id,
        expected_version=clean_version,
        expected_sha256=clean_sha,
        cfg=cfg,
        allow_live_build=allow_live_build,
    )

    temp_branch = f"precheck/fvtt-{clean_version}"
    if precheck:
        if current_branch == temp_branch:
            raise SyncUpstreamError(f"当前已在临时分支 {temp_branch!r} 上，请先切回原始分支。")
        if _git_ref_exists(resolved_dev, f"refs/heads/{temp_branch}"):
            _git_bytes(resolved_dev, ["branch", "-D", temp_branch])
        _git_bytes(resolved_dev, ["checkout", "-B", temp_branch, "HEAD"])

    dest_zip = resolved_dev / "plugin_packages" / f"{clean_mod}.zip"
    dest_dir = resolved_dev / "plugin_packages" / expected_plugin_id
    export_identity_path = resolved_dev / "scenes" / "app" / "export_identity.gd"
    v070_test_path = resolved_dev / "tests" / "check_v070_fvtt_and_doors.gd"
    active_l10n = l10n_runner or _default_l10n_runner
    active_tests = precheck_test_runner or _default_precheck_test_runner

    try:
        # 6. Atomically copy zip
        _atomic_copy_file(zip_path, dest_zip)
        if compute_file_sha256(dest_zip) != clean_sha:
            raise SyncUpstreamError(f"复制后目标 ZIP SHA-256 校验失败：{dest_zip}")

        # 7. Clean dest dir & extract zip 1:1
        _remove_dir_tree(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        resolved_dest_dir = dest_dir.resolve()
        for rel, raw_bytes in zip_entries.items():
            out_file = (resolved_dest_dir / Path(*rel.split("/"))).resolve()
            if not out_file.is_relative_to(resolved_dest_dir):
                raise SyncUpstreamError(f"越界解压路径拦截：{rel!r}")
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(raw_bytes)

        # 8. playtest_bundle_export parity check
        _verify_extracted_parity(dest_dir, zip_entries)

        # 9. Update version assertions by pattern matching
        _, export_id_count = _update_export_identity(export_identity_path, clean_version)
        _, v070_count = _update_v070_test(v070_test_path, clean_version)

        # 10. Localization checks
        chk_rc, chk_out, chk_err = active_l10n(resolved_dev, "--check")
        if chk_rc != 0:
            raise SyncUpstreamError(
                f"update-ui-translations.py --check 失败 (exit={chk_rc}):\n{chk_out}\n{chk_err}"
            )
        aud_rc, aud_out, aud_err = active_l10n(resolved_dev, "--audit")
        if aud_rc != 0:
            raise SyncUpstreamError(
                f"update-ui-translations.py --audit 失败 (exit={aud_rc}):\n{aud_out}\n{aud_err}"
            )
        audit_pending_keys = [
            line.strip()
            for line in aud_out.splitlines()
            if f"plugin_packages/{expected_plugin_id}/plugin.json" in line
        ]

        # 11. Stage in git index and verify index bytes 1:1
        stage_targets = [
            f"plugin_packages/{clean_mod}.zip",
            f"plugin_packages/{expected_plugin_id}",
            "scenes/app/export_identity.gd",
            "tests/check_v070_fvtt_and_doors.gd",
        ]
        _git_bytes(resolved_dev, ["add", "--all", "--", *stage_targets])
        _verify_git_index_parity(
            fus_dev_dir=resolved_dev,
            clean_mod=clean_mod,
            expected_plugin_id=expected_plugin_id,
            expected_sha256=clean_sha,
            zip_entries=zip_entries,
        )

        staged_status = _git_text(resolved_dev, ["diff", "--cached", "--name-only"])
        changed_files = [line.strip() for line in staged_status.splitlines() if line.strip()]

        # 12. Run consumer tests in precheck mode
        if precheck and not no_tests:
            active_tests(resolved_dev, cfg, godot_bin, clean_version)

        return SyncUpstreamReceipt(
            mod_name=clean_mod,
            plugin_id=expected_plugin_id,
            version=clean_version,
            sha256=clean_sha,
            file_count=len(zip_entries),
            mode="precheck" if precheck else "sync",
            fus_dev_dir=cfg.redact_path(resolved_dev),
            branch=temp_branch if precheck else current_branch,
            changed_files=changed_files,
            export_identity_replacements=export_id_count,
            v070_test_replacements=v070_count,
            audit_pending_keys=audit_pending_keys,
            precheck_cleaned=precheck,
        )
    finally:
        if precheck:
            _remove_dir_tree(dest_dir)
            _run_subprocess(["git", "-C", str(resolved_dev), "reset", "--hard", "HEAD"], cwd=resolved_dev, timeout=120)
            restore_target = orig_commit if current_branch == "HEAD" else current_branch
            _run_subprocess(["git", "-C", str(resolved_dev), "checkout", restore_target], cwd=resolved_dev, timeout=120)
            if _git_ref_exists(resolved_dev, f"refs/heads/{temp_branch}"):
                _run_subprocess(["git", "-C", str(resolved_dev), "branch", "-D", temp_branch], cwd=resolved_dev, timeout=60)


def format_receipt(receipt: SyncUpstreamReceipt) -> str:
    lines = [
        f"[SYNC-UPSTREAM:{receipt.mode.upper()}] {receipt.mod_name} (id={receipt.plugin_id}, v{receipt.version})",
        f"  目标仓库:   {receipt.fus_dev_dir} (branch={receipt.branch})",
        f"  SHA-256:    {receipt.sha256}",
        f"  文件条目数: {receipt.file_count}",
        f"  版本断言:   export_identity.gd={receipt.export_identity_replacements}, check_v070={receipt.v070_test_replacements}",
        f"  变更文件数: {len(receipt.changed_files)}",
    ]
    for cf in receipt.changed_files[:20]:
        lines.append(f"    - {cf}")
    if len(receipt.changed_files) > 20:
        lines.append(f"    ... 另有 {len(receipt.changed_files) - 20} 个已暂存文件")
    if receipt.audit_pending_keys:
        tag = "[WARN-PRECHECK]" if receipt.mode == "precheck" else "[WARN-L10N]"
        lines.append(
            f"  {tag} update-ui-translations.py --audit 检测到 {len(receipt.audit_pending_keys)} 条待审词条："
        )
        for item in receipt.audit_pending_keys:
            lines.append(f"    * {item}")
        if receipt.mode != "precheck":
            lines.append("  请更新 translations/ui_{zh_CN,zh_TW,en,es}.po 并运行 tools/update-ui-translations.py 刷新 ui.pot。")
    if receipt.mode == "sync":
        lines.append(
            f"  建议提交: git commit -m \"chore(plugins): sync {receipt.mod_name} v{receipt.version} from fuvtt-forge ({receipt.sha256[:12]})\""
        )
    elif receipt.precheck_cleaned:
        lines.append("  预检清理:   已清理临时分支并恢复工作树。")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sync_fvtt_to_fus.py",
        description="将已归档的确定性插件产物单向同步至可写 <FUS_DEV_DIR>（ansur-dev）",
    )
    parser.add_argument("--mod", default="fvtt-world-importer", help="插件目录名（默认 fvtt-world-importer）")
    parser.add_argument("--expected-version", default="0.4.0", help="期望版本号（默认 0.4.0）")
    parser.add_argument("--expected-sha256", required=True, help="期望归档 SHA-256（64 位十六进制）")
    parser.add_argument("--source", required=True, help="已归档产物目录（含 .zip、.fup、build-manifest.json）")
    parser.add_argument(
        "--precheck",
        action="store_true",
        help="预检模式：在临时分支 precheck/fvtt-<version> 同步并运行 5 项 FUS 消费者测试后恢复清理",
    )
    parser.add_argument("--allow-dirty", action="store_true", help="允许 <FUS_DEV_DIR> 存在未提交改动")
    parser.add_argument("--allow-live-build", action="store_true", help="允许直接从 build/<mod> 目录同步")
    parser.add_argument("--no-tests", action="store_true", help="在 --precheck 模式下跳过执行 FUS 测试")
    parser.add_argument("--godot-bin", dest="godot_bin", help="显式指定 Godot 控制台可执行文件路径")
    return parser


def main(argv: list[str] | None = None, *, config: WorkspaceConfig | None = None) -> int:
    _configure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        receipt = run_sync(
            mod_name=args.mod,
            expected_version=args.expected_version,
            expected_sha256=args.expected_sha256,
            source=args.source,
            precheck=args.precheck,
            allow_dirty=args.allow_dirty,
            allow_live_build=args.allow_live_build,
            no_tests=args.no_tests,
            godot_bin=args.godot_bin,
            config=config,
        )
    except (SyncUpstreamError, ConfigError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    print(format_receipt(receipt))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
