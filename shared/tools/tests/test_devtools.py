"""Comprehensive unit tests for Fu vtt zero-dependency developer toolchain."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid
import zipfile

TOOLS_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = TOOLS_DIR.parents[1]
TEST_TMP_ROOT = WORKSPACE_ROOT / ".cache" / "test_tmp"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import fuvtt_cli  # noqa: E402
import sync_fvtt_to_fus  # noqa: E402
from sync_fvtt_to_fus import SyncUpstreamError, run_sync as run_upstream_sync  # noqa: E402
from fuvtt_devtools.client_inspector import (  # noqa: E402
    CONTRACT_WATCH_FILES,
    GIT_PRACTICE_WATCH_FILES,
    PckFormatError,
    STEAM_EXTERNAL_PRACTICE_DLL_REL,
    STEAM_EXTERNAL_STORAGE_JSON_REL,
    build_synthetic_embedded_pck_exe,
    extract_embedded_pck,
    format_inspection_report,
    inspect_client,
    parse_embedded_pck,
    parse_embedded_pck_stream,
)
from fuvtt_devtools.deployer import (  # noqa: E402
    DeployError,
    build_reconciled_settings,
    compute_directory_file_hashes,
    compute_zip_file_hashes,
    create_dev_http_server,
    discover_built_packages,
    format_serve_banner,
    merge_registry_plugin_entry,
    resolve_hosted_zip,
    safe_extract_zip,
    sync_mod,
)
from fuvtt_devtools.env_config import (  # noqa: E402
    ConfigError,
    DEFAULT_FUS_SOURCE_REF,
    DEFAULT_WORKSPACE_ROOT,
    WorkspaceConfig,
    load_config,
    parse_dotenv_file,
    redact_path,
)
from fuvtt_devtools.host_verifier import (  # noqa: E402
    _write_synthetic_sample,
    analyze_godot_logs,
    prepare_probe_workspace,
    verify_mod_with_host,
)
from fuvtt_devtools.packager import PackageError, build_mod, bump_patch_version, compute_file_sha256  # noqa: E402
from fuvtt_devtools.scaffold import ScaffoldError, scaffold_mod  # noqa: E402
from fuvtt_devtools.validator import (  # noqa: E402
    MAX_MANIFEST_BYTES,
    UTF8_BOM,
    strip_gdscript_comments,
    validate_mod_dir,
    validate_mods,
    validate_zip_archive,
)


def _make_mock_fobr_zip(host_api: int = 1, entry_body: str = "extends RefCounted\n") -> bytes:
    buf = io.BytesIO()
    manifest = {
        "schema": "fus.session-plugin.v1",
        "host_api": host_api,
        "scope": "session",
        "id": "fobr_world_import",
        "version": "0.5.1",
        "name": "FOBR 导入",
        "entry": "entry.gd",
        "import_extensions": ["fobr"],
        "settings": [],
    }
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("plugin.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("entry.gd", entry_body)
    return buf.getvalue()


class BaseDevtoolsTestCase(unittest.TestCase):
    """Creates an isolated mock workspace inside `.cache/test_tmp/<uuid>/`."""

    def setUp(self) -> None:
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.case_dir = TEST_TMP_ROOT / f"case_{uuid.uuid4().hex[:10]}"
        self.ws_root = self.case_dir / "mock_ws"
        self.fake_steam_dir = self.case_dir / "FakeSteam" / "Fu vtt"
        self.fake_fus_repo = self.case_dir / "FakeFusRepo"
        self.fake_godot_bin = self.case_dir / "FakeGodot" / "Godot_v4.8-beta1_mono_win64_console.exe"

        # Build mock workspace layout
        (self.ws_root / "mods" / "_template" / "src").mkdir(parents=True, exist_ok=True)
        (self.ws_root / "mods" / "_template" / "assets").mkdir(parents=True, exist_ok=True)
        (self.ws_root / "mods" / "_template" / "src" / ".gitkeep").write_bytes(b"")
        (self.ws_root / "mods" / "_template" / "assets" / ".gitkeep").write_bytes(b"")

        template_manifest = {
            "schema": "fus.session-plugin.v1",
            "host_api": 1,
            "scope": "session",
            "id": "template_mod",
            "version": "0.1.0",
            "name": "Template Mod",
            "description": "基于 Fu vtt 防腐层 SDK 构建的会话导入插件模板。",
            "entry": "entry.gd",
            "import_extensions": ["fusdemo"],
            "import_action_label": "导入示例场景文件",
            "settings": [
                {
                    "id": "proxy",
                    "type": "string",
                    "label": "图片下载代理",
                    "default": "",
                },
                {
                    "id": "include_hidden",
                    "type": "bool",
                    "label": "包含隐藏物件",
                    "default": True,
                },
            ],
        }
        (self.ws_root / "mods" / "_template" / "plugin.json").write_bytes(
            (json.dumps(template_manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        )
        (self.ws_root / "mods" / "_template" / "entry.gd").write_bytes(
            (
                "extends RefCounted\n\n"
                "func inspect_import(path: String, options: Dictionary, host: RefCounted) -> Dictionary:\n"
                "\treturn {\"ok\": true}\n\n"
                "func prepare_import(path: String, options: Dictionary, host: RefCounted) -> Dictionary:\n"
                "\treturn {\"ok\": true}\n"
            ).encode("utf-8")
        )
        (self.ws_root / "mods" / "_template" / "AGENTS.md").write_bytes(
            (
                "# 插件模板（`<mod-name>`）\n"
                "- 标识：`template-mod` (`template_mod`)\n"
                "python shared/tools/fuvtt_cli.py validate _template\n"
                "python shared/tools/fuvtt_cli.py build _template --bump-dev\n"
                "python shared/tools/fuvtt_cli.py sync _template\n"
            ).encode("utf-8")
        )

        # Populate mock shared/sdk/fu_sdk/
        sdk_root = self.ws_root / "shared" / "sdk" / "fu_sdk"
        (sdk_root / "adapters").mkdir(parents=True, exist_ok=True)
        (sdk_root / "v1.gd").write_bytes(b"extends RefCounted\nconst SDK_VERSION := \"1.1.0\"\n")
        (sdk_root / "adapters" / "host_v1_adapter.gd").write_bytes(
            b"extends RefCounted\nconst WORLD_UNITS_PER_CELL := 64.0\n"
        )

        # Mock .env.local inside mock_ws (never reading real workspace .env.local)
        self.env_file = self.ws_root / ".env.local"
        self.env_file.write_bytes(
            (
                "# Mock environment config\n"
                f'FUVTT_INSTALL_DIR="{self.fake_steam_dir.as_posix()}" # inline comment\n'
                "BUILD_DIR=build\n"
                "CACHE_DIR=.cache\n"
            ).encode("utf-8")
        )
        self.cfg: WorkspaceConfig = load_config(self.ws_root, env_file=self.env_file, environ={})

    def tearDown(self) -> None:
        if self.case_dir.exists():
            shutil.rmtree(self.case_dir, ignore_errors=True)

    @classmethod
    def tearDownClass(cls) -> None:
        if TEST_TMP_ROOT.exists():
            try:
                if not any(TEST_TMP_ROOT.iterdir()):
                    TEST_TMP_ROOT.rmdir()
            except OSError:
                pass


class EnvConfigTests(BaseDevtoolsTestCase):
    def test_default_workspace_root_points_to_monorepo_root(self) -> None:
        self.assertEqual(DEFAULT_WORKSPACE_ROOT, WORKSPACE_ROOT.resolve())
        self.assertTrue((DEFAULT_WORKSPACE_ROOT / "AGENTS.md").is_file())
        self.assertTrue((DEFAULT_WORKSPACE_ROOT / "mods" / "_template").is_dir())

    def test_dotenv_parsing_and_env_override(self) -> None:
        self.assertEqual(self.cfg.fuvtt_install_dir, self.fake_steam_dir.resolve())
        self.assertEqual(self.cfg.build_dir, (self.ws_root / "build").resolve())
        self.assertEqual(self.cfg.cache_dir, (self.ws_root / ".cache").resolve())
        self.assertEqual(self.cfg.fus_source_ref, DEFAULT_FUS_SOURCE_REF)
        self.assertIsNone(self.cfg.fus_repo_dir)
        self.assertIsNone(self.cfg.godot_bin)

        override_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={
                "BUILD_DIR": "build/custom_out",
                "FUS_REPO_DIR": str(self.fake_fus_repo),
                "FUS_SOURCE_REF": "origin/codex/fuvtt-v056-map-editors",
                "GODOT_BIN": str(self.fake_godot_bin),
            },
        )
        self.assertEqual(override_cfg.build_dir, (self.ws_root / "build" / "custom_out").resolve())
        self.assertEqual(override_cfg.resolve_fus_repo_dir(), self.fake_fus_repo.resolve())
        self.assertEqual(override_cfg.fus_source_ref, "origin/codex/fuvtt-v056-map-editors")
        self.assertEqual(override_cfg.resolve_godot_bin(), self.fake_godot_bin.resolve())

    def test_redact_path_hides_install_fus_repo_and_godot_bin(self) -> None:
        rich_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={
                "FUS_REPO_DIR": str(self.fake_fus_repo),
                "GODOT_BIN": str(self.fake_godot_bin),
            },
        )
        secret_msg = (
            f"steam={self.fake_steam_dir.resolve()}\\FUS_Data\\session_plugins | "
            f"repo={self.fake_fus_repo.resolve().as_posix()}/project.godot | "
            f"godot={self.fake_godot_bin.resolve()}"
        )
        redacted = rich_cfg.redact_path(secret_msg)
        self.assertNotIn("FakeSteam", redacted)
        self.assertNotIn("FakeFusRepo", redacted)
        self.assertNotIn("FakeGodot", redacted)
        self.assertIn("<FUVTT_INSTALL_DIR>", redacted)
        self.assertIn("<FUS_REPO_DIR>", redacted)
        self.assertIn("<GODOT_BIN>", redacted)

        direct = redact_path(
            self.fake_steam_dir.resolve().as_posix() + "/FUS_Data/session_plugins/registry.json",
            self.fake_steam_dir,
        )
        self.assertEqual(direct, "<FUVTT_INSTALL_DIR>/FUS_Data/session_plugins/registry.json")

    def test_out_of_bounds_build_or_cache_dir_blocked(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(
                self.ws_root,
                env_file=self.env_file,
                environ={"BUILD_DIR": "../outside_sandbox"},
            )
        with self.assertRaises(ConfigError):
            load_config(
                self.ws_root,
                env_file=self.env_file,
                environ={"CACHE_DIR": str(self.case_dir.resolve())},
            )
        with self.assertRaises(ConfigError):
            load_config(
                self.ws_root,
                env_file=self.env_file,
                environ={"BUILD_DIR": "."},
            )

    def test_session_plugins_resolution_and_macos_fallback(self) -> None:
        default_sp = self.cfg.resolve_session_plugins_dir(platform_name="win32")
        self.assertEqual(
            default_sp,
            (self.fake_steam_dir / "FUS_Data" / "session_plugins").resolve(),
        )

        sub_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={"FUVTT_MODS_SUBDIR": "CustomData/plugins"},
        )
        self.assertEqual(
            sub_cfg.resolve_session_plugins_dir(),
            (self.fake_steam_dir / "CustomData" / "plugins").resolve(),
        )

        no_install_cfg = load_config(self.ws_root, env_file=self.ws_root / "nonexistent.env", environ={})
        fake_home = self.case_dir / "mac_home"
        mac_sp = no_install_cfg.resolve_session_plugins_dir(platform_name="darwin", home_dir=fake_home)
        self.assertEqual(
            mac_sp,
            (fake_home / "Library" / "Application Support" / "FuVTT" / "session_plugins").resolve(),
        )

    def test_r4_agents_and_env_example_placeholder_hygiene(self) -> None:
        local_path_re = re.compile(
            r"(?:[A-Za-z]:[/\\](?:Users|Program Files|Steam|DND|Projects|Work|home)[/\\]|/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/)"
        )
        root_agents = (WORKSPACE_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("<FUS_REPO_DIR>", root_agents)
        self.assertNotRegex(root_agents, local_path_re)

        for mod_agents in sorted((WORKSPACE_ROOT / "mods").glob("*/AGENTS.md")):
            self.assertNotRegex(
                mod_agents.read_text(encoding="utf-8"),
                local_path_re,
                msg=f"Hardcoded local path found in {mod_agents}",
            )

        env_example_path = WORKSPACE_ROOT / ".env.example"
        self.assertTrue(env_example_path.is_file())
        env_example = env_example_path.read_text(encoding="utf-8")
        self.assertNotRegex(env_example, local_path_re)
        self.assertRegex(env_example, r"(?m)^FUVTT_INSTALL_DIR=\s*$")
        self.assertRegex(env_example, r"(?m)^FUS_REPO_DIR=\s*$")
        self.assertRegex(env_example, r"(?m)^GODOT_BIN=\s*$")

    def test_windows_backslash_fus_repo_dir_parsing_and_redaction(self) -> None:
        win_repo_val = str(self.fake_fus_repo.resolve()).replace("/", "\\")
        win_env = self.ws_root / ".env.win_test"
        win_env.write_bytes(
            (
                f"FUS_REPO_DIR={win_repo_val}\n"
                "FUS_SOURCE_REF=origin/codex/playtest-v060-20261122\n"
                "BUILD_DIR=build\n"
                "CACHE_DIR=.cache\n"
            ).encode("utf-8")
        )
        cfg = load_config(self.ws_root, env_file=win_env, environ={})
        self.assertEqual(cfg.fus_repo_dir, self.fake_fus_repo.resolve())
        self.assertEqual(cfg.resolve_fus_repo_dir(), self.fake_fus_repo.resolve())
        redacted = cfg.redact_path(f"repo={win_repo_val}\\project.godot")
        self.assertIn("<FUS_REPO_DIR>", redacted)
        self.assertNotIn("FakeFusRepo", redacted)


class ScaffoldTests(BaseDevtoolsTestCase):
    def test_scaffold_kebab_to_snake_and_placeholders(self) -> None:
        res = scaffold_mod(
            "my-awesome-mod",
            config=self.cfg,
            display_name="我的超酷模组",
            import_extensions=[".UVTT", "dd2vtt"],
        )
        self.assertEqual(res.mod_name, "my-awesome-mod")
        self.assertEqual(res.plugin_id, "my_awesome_mod")
        self.assertTrue(res.manifest_path.is_file())
        self.assertFalse(res.manifest_path.read_bytes().startswith(UTF8_BOM))

        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "my_awesome_mod")
        self.assertEqual(manifest["name"], "我的超酷模组")
        self.assertEqual(manifest["import_extensions"], ["uvtt", "dd2vtt"])

        agents_md = (res.target_dir / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("validate my-awesome-mod", agents_md)
        self.assertNotIn("validate _template", agents_md)

        report = validate_mod_dir(res.target_dir, mod_name="my-awesome-mod", sdk_dir=self.cfg.sdk_dir)
        self.assertTrue(report.ok, msg=f"Unexpected validation errors: {report.errors}")

    def test_scaffold_rejects_invalid_names_lengths_and_extensions(self) -> None:
        for bad_name in ("_template", "MyMod", "my_mod", "-leading", "trailing-", "double--dash", "", "a" * 65):
            with self.assertRaises(ScaffoldError, msg=f"Expected failure for {bad_name!r}"):
                scaffold_mod(bad_name, config=self.cfg)

        with self.assertRaises(ScaffoldError):
            scaffold_mod("too-long-title", config=self.cfg, display_name="X" * 81)
        with self.assertRaises(ScaffoldError):
            scaffold_mod("too-many-exts", config=self.cfg, import_extensions=[f"e{i}" for i in range(9)])
        with self.assertRaises(ScaffoldError):
            scaffold_mod("too-long-ext", config=self.cfg, import_extensions=["abcdefghijklm"])

        scaffold_mod("valid-mod", config=self.cfg)
        with self.assertRaises(ScaffoldError):
            scaffold_mod("valid-mod", config=self.cfg, force=False)
        scaffold_mod("valid-mod", config=self.cfg, force=True)


class ValidatorTests(BaseDevtoolsTestCase):
    def test_detects_utf8_bom(self) -> None:
        res = scaffold_mod("bom-test", config=self.cfg)
        raw = res.manifest_path.read_bytes()
        res.manifest_path.write_bytes(UTF8_BOM + raw)

        report = validate_mod_dir(res.target_dir, mod_name="bom-test")
        self.assertFalse(report.ok)
        self.assertTrue(any("BOM" in err for err in report.errors), msg=str(report.errors))

    def test_detects_illegal_settings_numeric_type_and_missing_settings_array(self) -> None:
        res = scaffold_mod("bad-settings", config=self.cfg)
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["settings"].append({"id": "grid_size", "type": "int", "label": "网格尺寸", "default": 64})
        res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))

        report = validate_mod_dir(res.target_dir, mod_name="bad-settings")
        self.assertFalse(report.ok)
        self.assertTrue(any("settings[2].type='int'" in err for err in report.errors), msg=str(report.errors))

        # Missing `settings` key must fail (hard required by PluginPackageJob.cs:106)
        del manifest["settings"]
        res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))
        report_missing = validate_mod_dir(res.target_dir, mod_name="bad-settings")
        self.assertFalse(report_missing.ok)
        self.assertTrue(any("invalid_plugin_settings" in err for err in report_missing.errors))

        # Empty `settings: []` must pass
        manifest["settings"] = []
        res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))
        report_empty = validate_mod_dir(res.target_dir, mod_name="bad-settings")
        self.assertTrue(report_empty.ok, msg=str(report_empty.errors))

    def test_practice_csharp_id_length_and_field_bounds(self) -> None:
        res = scaffold_mod("bounds-test", config=self.cfg)
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["id"] = "9_starts_with_digit"
        manifest["name"] = "A" * 81
        manifest["description"] = "D" * 2001
        manifest["import_extensions"] = [f"ext{i}" for i in range(9)]
        manifest["settings"] = [
            {
                "id": "_leading_underscore",
                "type": "string",
                "label": "L" * 81,
                "default": "x" * 2049,
            }
        ]
        res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))

        report = validate_mod_dir(res.target_dir, mod_name="bounds-test")
        self.assertFalse(report.ok)
        joined = "\n".join(report.errors)
        self.assertIn("^[a-z][a-z0-9_]{0,63}$", joined)
        self.assertIn("name 长度", joined)
        self.assertIn("description 长度", joined)
        self.assertIn("import_extensions 数量", joined)
        self.assertIn("label 长度", joined)
        self.assertIn("plugin_setting_limit", joined)

    def test_settings_max_32_and_extension_max_12_chars(self) -> None:
        res = scaffold_mod("limit-test", config=self.cfg)
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["settings"] = [
            {"id": f"opt_{i}", "type": "bool", "label": f"选项 {i}", "default": False} for i in range(33)
        ]
        manifest["import_extensions"] = ["toolongext123"]
        res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))

        report = validate_mod_dir(res.target_dir, mod_name="limit-test")
        self.assertFalse(report.ok)
        joined = "\n".join(report.errors)
        self.assertIn("超过宿主上限 32", joined)
        self.assertIn("1..12 位", joined)

    def test_manifest_size_limit_128_kib_and_entry_subdirectory_support(self) -> None:
        res = scaffold_mod("subentry-mod", config=self.cfg)
        sub_entry = res.target_dir / "src" / "main_entry.gd"
        sub_entry.write_bytes(res.entry_path.read_bytes())
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["entry"] = "src/main_entry.gd"
        res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))

        ok_report = validate_mod_dir(res.target_dir, mod_name="subentry-mod")
        self.assertTrue(ok_report.ok, msg=str(ok_report.errors))

        # Invalid entry characters & whitespace-only/padded entry rejected (PluginPackageJob parity)
        for bad_entry in ("src/bad entry!.gd", "   ", " entry.gd "):
            manifest["entry"] = bad_entry
            res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))
            bad_entry_report = validate_mod_dir(res.target_dir, mod_name="subentry-mod")
            self.assertFalse(bad_entry_report.ok, msg=f"Expected rejection for entry={bad_entry!r}")
            self.assertTrue(
                any("invalid_plugin_entry" in e for e in bad_entry_report.errors),
                msg=f"Missing invalid_plugin_entry for entry={bad_entry!r}: {bad_entry_report.errors}",
            )

        # Oversized plugin.json (> 128 KiB) rejected
        manifest["entry"] = "src/main_entry.gd"
        manifest["extra_blob"] = "z" * (MAX_MANIFEST_BYTES + 1024)
        res.manifest_path.write_bytes(json.dumps(manifest).encode("utf-8"))
        big_report = validate_mod_dir(res.target_dir, mod_name="subentry-mod")
        self.assertFalse(big_report.ok)
        self.assertTrue(any("plugin_manifest_limit" in e for e in big_report.errors))

    def test_zip_archive_checks_case_collision_symlink_and_trailing_dot(self) -> None:
        bad_zip = self.case_dir / "bad_rules.zip"
        with zipfile.ZipFile(bad_zip, mode="w") as zf:
            zf.writestr("plugin.json", "{}")
            zf.writestr("Entry.gd", "extends RefCounted\n")
            zf.writestr("entry.gd", "extends RefCounted\n")
            zf.writestr("bad_dir./file.txt", "oops")
            link_info = zipfile.ZipInfo("link.gd")
            link_info.external_attr = (0o120777 << 16)
            zf.writestr(link_info, "entry.gd")

        errs = validate_zip_archive(bad_zip)
        joined = "\n".join(errs)
        self.assertIn("大小写冲突", joined)
        self.assertIn("zip_link_rejected", joined)
        self.assertIn("以 '.' 或空格结尾", joined)

    def test_detects_missing_or_commented_prepare_import(self) -> None:
        res = scaffold_mod("missing-hook", config=self.cfg)
        res.entry_path.write_bytes(
            (
                "extends RefCounted\n"
                "func inspect_import(path, options, host):\n"
                "\treturn {\"ok\": true}\n"
                "# func prepare_import(path, options, host):\n"
                "# \tpass\n"
            ).encode("utf-8")
        )
        report = validate_mod_dir(res.target_dir, mod_name="missing-hook")
        self.assertFalse(report.ok)
        self.assertTrue(any("prepare_import" in err for err in report.errors), msg=str(report.errors))

    def test_detects_dot_prefixed_extension_and_boolean_host_api(self) -> None:
        res = scaffold_mod("bad-ext", config=self.cfg)
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["host_api"] = True
        manifest["import_extensions"] = [".uvtt"]
        res.manifest_path.write_bytes(json.dumps(manifest, indent=2).encode("utf-8"))

        report = validate_mod_dir(res.target_dir, mod_name="bad-ext")
        self.assertFalse(report.ok)
        self.assertTrue(any("host_api" in err for err in report.errors))
        self.assertTrue(any("import_extensions" in err for err in report.errors))

    def test_validate_all_falls_back_to_template_when_empty(self) -> None:
        reports = validate_mods(self.cfg, select_all=True)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].mod_name, "_template")
        self.assertTrue(reports[0].ok)

    def test_validator_rejects_missing_refcounted_and_too_few_files(self) -> None:
        res = scaffold_mod("no-refcount", config=self.cfg)
        res.entry_path.write_bytes(
            b"extends Node\nfunc prepare_import(path, options, host):\n\treturn {}\n"
        )
        rep = validate_mod_dir(res.target_dir, mod_name="no-refcount")
        self.assertFalse(rep.ok)
        joined = "\n".join(rep.errors)
        self.assertIn("extends RefCounted", joined)
        self.assertIn("inspect_import", joined)

        # Single-file directory without SDK violates plugin_file_limit (< 2)
        solo_dir = self.ws_root / "mods" / "solo-file"
        solo_dir.mkdir(parents=True, exist_ok=True)
        (solo_dir / "plugin.json").write_bytes(res.manifest_path.read_bytes())
        solo_rep = validate_mod_dir(solo_dir, mod_name="solo-file", sdk_dir=None)
        self.assertFalse(solo_rep.ok)
        self.assertTrue(any("plugin_file_limit" in e for e in solo_rep.errors))


class PackagerTests(BaseDevtoolsTestCase):
    def test_deterministic_zip_sdk_bundling_file_hashes_and_bump_dev(self) -> None:
        res = scaffold_mod("uvtt-importer", config=self.cfg, import_extensions=["uvtt"])
        helper_gd = res.target_dir / "src" / "parser.gd"
        helper_gd.write_bytes(b"extends RefCounted\n")
        # Non-runtime top-level docs/ and tests/ must be excluded from packaged archives
        (res.target_dir / "docs" / "plans").mkdir(parents=True, exist_ok=True)
        (res.target_dir / "docs" / "architecture.md").write_text("# Arch\n", encoding="utf-8")
        (res.target_dir / "docs" / "plans" / "blueprint.md").write_text("# Plan\n", encoding="utf-8")
        (res.target_dir / "tests").mkdir(parents=True, exist_ok=True)
        (res.target_dir / "tests" / "test_mod.py").write_text("assert True\n", encoding="utf-8")
        (res.target_dir / "tests" / "probe.gd").write_text("class_name TestOnlyProbe\nextends SceneTree\n", encoding="utf-8")

        art1 = build_mod("uvtt-importer", config=self.cfg)
        bytes1 = art1.zip_path.read_bytes()

        future = time.time() + 120
        os.utime(res.entry_path, (future, future))
        art2 = build_mod("uvtt-importer", config=self.cfg)
        bytes2 = art2.zip_path.read_bytes()

        self.assertEqual(art1.sha256, art2.sha256)
        self.assertEqual(bytes1, bytes2)
        self.assertTrue(art1.sdk_bundled)

        bm = json.loads(art1.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(bm["schema"], "fus.session-plugin.v1")
        self.assertEqual(bm["host_api"], 1)
        self.assertEqual(bm["file_count"], len(art1.files))
        self.assertIn("file_hashes", bm)
        self.assertEqual(set(bm["file_hashes"].keys()), set(art1.files))
        for digest in bm["file_hashes"].values():
            self.assertRegex(digest, r"^[a-f0-9]{64}$")

        with zipfile.ZipFile(art1.zip_path, "r") as zf:
            names = zf.namelist()
            for name in names:
                self.assertNotIn("\\", name)
                self.assertFalse(name.startswith("/"))
            self.assertIn("plugin.json", names)
            self.assertIn("entry.gd", names)
            self.assertIn("src/parser.gd", names)
            self.assertIn("lib/fu_sdk/v1.gd", names)
            self.assertNotIn("AGENTS.md", names)
            self.assertNotIn("src/.gitkeep", names)
            self.assertFalse(any(n.startswith("docs/") for n in names))
            self.assertFalse(any(n.startswith("tests/") for n in names))

        art3 = build_mod("uvtt-importer", config=self.cfg, bump_dev=True)
        self.assertEqual(art3.version, "0.1.1")
        self.assertNotEqual(art3.sha256, art1.sha256)
        raw_manifest = (res.target_dir / "plugin.json").read_bytes()
        self.assertFalse(raw_manifest.startswith(UTF8_BOM))
        self.assertEqual(json.loads(raw_manifest.decode("utf-8"))["version"], "0.1.1")

        # Verify prerelease numeric patch bump
        self.assertEqual(bump_patch_version("0.2.3-beta.1+exp"), "0.2.4-beta.1+exp")

        # PackageError when validation fails
        (res.target_dir / "plugin.json").write_bytes(UTF8_BOM + raw_manifest)
        with self.assertRaises(PackageError):
            build_mod("uvtt-importer", config=self.cfg)

    def test_packager_no_sdk_mode_and_zip_min_entries_guard(self) -> None:
        scaffold_mod("lite-mod", config=self.cfg, import_extensions=["uvtt"])
        art = build_mod("lite-mod", config=self.cfg, no_sdk=True)
        self.assertFalse(art.sdk_bundled)
        self.assertEqual(art.files, ["entry.gd", "plugin.json"])

        one_entry_zip = self.case_dir / "one_entry.zip"
        with zipfile.ZipFile(one_entry_zip, mode="w") as zf:
            zf.writestr("plugin.json", "{}")
        errs = validate_zip_archive(one_entry_zip)
        self.assertTrue(any("plugin_file_limit" in e for e in errs))

    def test_workspace_mods_build_embeds_all_35_modular_sdk_scripts(self) -> None:
        real_sdk_dir = WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk"
        expected_sdk_rels = sorted(
            p.relative_to(real_sdk_dir).as_posix() for p in real_sdk_dir.rglob("*.gd")
        )
        self.assertEqual(len(expected_sdk_rels), 35)

        iso_cfg = WorkspaceConfig(
            workspace_root=WORKSPACE_ROOT.resolve(),
            mods_dir=WORKSPACE_ROOT / "mods",
            sdk_dir=real_sdk_dir,
            build_dir=(self.case_dir / "iso_pkg_build").resolve(),
            cache_dir=(self.case_dir / "iso_pkg_cache").resolve(),
            fuvtt_install_dir=self.cfg.fuvtt_install_dir,
            fus_repo_dir=self.cfg.fus_repo_dir,
            fus_source_ref=self.cfg.fus_source_ref,
            godot_bin=self.cfg.godot_bin,
        )

        candidate_mods = ["_template", "sdk-log-console"]
        if (WORKSPACE_ROOT / "mods" / "fvtt-world-importer" / "plugin.json").is_file():
            candidate_mods.append("fvtt-world-importer")
        for mod_name in candidate_mods:
            art = build_mod(mod_name, config=iso_cfg)
            self.assertTrue(art.sdk_bundled, msg=f"{mod_name} expected sdk_bundled=True")
            self.assertGreaterEqual(len(art.files), 37)
            self.assertLessEqual(len(art.files), 1000)

            bm = json.loads(art.manifest_path.read_text(encoding="utf-8"))
            file_hashes = bm["file_hashes"]
            with zipfile.ZipFile(art.zip_path, "r") as zf:
                names = set(zf.namelist())
                for rel in expected_sdk_rels:
                    arc_name = f"lib/fu_sdk/{rel}"
                    self.assertIn(arc_name, names, msg=f"{mod_name} missing {arc_name}")
                    payload = zf.read(arc_name)
                    self.assertFalse(payload.startswith(UTF8_BOM), msg=f"{mod_name} BOM in {arc_name}")
                    self.assertNotIn(b"\r", payload, msg=f"{mod_name} CR in {arc_name}")
                    self.assertEqual(
                        file_hashes.get(arc_name),
                        hashlib.sha256(payload).hexdigest(),
                        msg=f"{mod_name} hash mismatch for {arc_name}",
                    )


class DeployerTests(BaseDevtoolsTestCase):
    def test_sync_writes_full_practice_registry_fields_and_reconciles_settings(self) -> None:
        res = scaffold_mod("map-pack", config=self.cfg, import_extensions=["dd2vtt"])
        target_sp = self.fake_steam_dir / "FUS_Data" / "session_plugins"

        target_sp.mkdir(parents=True, exist_ok=True)
        initial_registry = {
            "version": 1,
            "custom_top_flag": "keep_me",
            "playtest_fobr_offered": True,
            "plugins": {
                "fobr_world_import": {
                    "manifest": {"id": "fobr_world_import", "version": "0.5.1"},
                    "directory": "packages/fobr_world_import/abc",
                    "sha256": "a" * 64,
                    "enabled": True,
                }
            },
        }
        (target_sp / "registry.json").write_bytes(json.dumps(initial_registry, indent=2).encode("utf-8"))

        # First sync must write file_hashes, settings, source_url, installed_at
        sync1 = sync_mod("map-pack", config=self.cfg)
        self.assertTrue(sync1.rebuilt)
        self.assertGreaterEqual(sync1.file_hashes_count, 4)

        reg1 = json.loads((target_sp / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(reg1["custom_top_flag"], "keep_me")
        mp1 = reg1["plugins"]["map_pack"]
        self.assertEqual(mp1["directory"], f"packages/map_pack/{sync1.sha256}")
        self.assertTrue(mp1["enabled"])
        self.assertEqual(mp1["source_url"], "")
        self.assertTrue(mp1["installed_at"].endswith("Z"))
        self.assertEqual(mp1["settings"], {"proxy": "", "include_hidden": True})
        self.assertIn("plugin.json", mp1["file_hashes"])
        self.assertIn("entry.gd", mp1["file_hashes"])
        self.assertEqual(
            mp1["file_hashes"]["entry.gd"],
            hashlib.sha256((sync1.package_dir / "entry.gd").read_bytes()).hexdigest(),
        )

        # Simulate user saving custom settings, obsolete key, source_url, and disabling plugin
        mp1["settings"] = {
            "proxy": "http://127.0.0.1:7890",
            "include_hidden": False,
            "obsolete_old_key": "should_be_pruned",
        }
        mp1["source_url"] = "http://127.0.0.1:8765/map-pack.zip"
        mp1["enabled"] = False
        (target_sp / "registry.json").write_bytes(json.dumps(reg1, ensure_ascii=False, indent=2).encode("utf-8"))

        # Add a new setting to manifest, bump version, and sync again
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["settings"].append(
            {"id": "wall_width", "type": "string", "label": "墙体宽度", "default": "12"}
        )
        res.manifest_path.write_bytes(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        art_v2 = build_mod("map-pack", config=self.cfg, bump_dev=True)
        sync2 = sync_mod("map-pack", config=self.cfg)
        self.assertEqual(sync2.version, "0.1.1")

        reg2_bytes = (target_sp / "registry.json").read_bytes()
        self.assertFalse(reg2_bytes.startswith(UTF8_BOM))
        reg2 = json.loads(reg2_bytes.decode("utf-8"))
        mp2 = reg2["plugins"]["map_pack"]
        self.assertEqual(mp2["sha256"], art_v2.sha256)
        self.assertEqual(
            mp2["settings"],
            {"proxy": "http://127.0.0.1:7890", "include_hidden": False, "wall_width": "12"},
        )
        self.assertEqual(mp2["source_url"], "http://127.0.0.1:8765/map-pack.zip")
        self.assertFalse(mp2["enabled"])
        self.assertIn("fobr_world_import", reg2["plugins"])

    def test_sync_blocks_downgrade_and_handles_same_version_conflict_flag(self) -> None:
        res = scaffold_mod("ver-guard", config=self.cfg, import_extensions=["uvtt"])
        # Set version to 0.2.0 and sync
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["version"] = "0.2.0"
        res.manifest_path.write_bytes(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        sync1 = sync_mod("ver-guard", config=self.cfg)
        old_pkg_dir = sync1.package_dir
        self.assertTrue(old_pkg_dir.is_dir())

        # Attempt downgrade to 0.1.9 -> rejected with plugin_version_older
        manifest["version"] = "0.1.9"
        res.manifest_path.write_bytes(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        build_mod("ver-guard", config=self.cfg)
        with self.assertRaises(DeployError) as cm_down:
            sync_mod("ver-guard", config=self.cfg)
        self.assertIn("plugin_version_older", str(cm_down.exception))

        # Restore 0.2.0 but change entry.gd -> same version different sha256 -> plugin_version_conflict
        manifest["version"] = "0.2.0"
        res.manifest_path.write_bytes(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        res.entry_path.write_bytes(res.entry_path.read_bytes() + b"\n# dev edit\n")
        build_mod("ver-guard", config=self.cfg)

        with self.assertRaises(DeployError) as cm_conf:
            sync_mod("ver-guard", config=self.cfg, allow_same_version=False)
        self.assertIn("plugin_version_conflict", str(cm_conf.exception))

        # With allow_same_version=True -> succeeds and removes obsolete old sha256 package dir
        sync2 = sync_mod("ver-guard", config=self.cfg, allow_same_version=True)
        self.assertNotEqual(sync2.sha256, sync1.sha256)
        self.assertTrue(sync2.package_dir.is_dir())
        self.assertFalse(old_pkg_dir.exists())
        self.assertEqual(sync2.cleaned_old_package_dir, old_pkg_dir.resolve())

    def test_build_reconciled_settings_rejects_oversized_string_back_to_default(self) -> None:
        manifest = {
            "settings": [
                {"id": "proxy", "type": "string", "label": "代理", "default": "http://default"},
                {"id": "flag", "type": "bool", "label": "开关", "default": True},
            ]
        }
        reconciled = build_reconciled_settings(
            manifest,
            {"proxy": "x" * 3000, "flag": "not_a_bool", "stale": 123},
        )
        self.assertEqual(reconciled, {"proxy": "http://default", "flag": True})

    def test_safe_extract_blocks_zip_traversal_symlink_and_serve_alias_routing(self) -> None:
        evil_zip = self.case_dir / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escape.gd", "extends RefCounted\n")
        with self.assertRaises(DeployError):
            safe_extract_zip(evil_zip, self.case_dir / "extract_out")

        symlink_zip = self.case_dir / "symlink.zip"
        with zipfile.ZipFile(symlink_zip, "w") as zf:
            info = zipfile.ZipInfo("link.gd")
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, "target.gd")
        with self.assertRaises(DeployError):
            safe_extract_zip(symlink_zip, self.case_dir / "extract_symlink_out")

        scaffold_mod("my-cool-mod", config=self.cfg)
        art = build_mod("my-cool-mod", config=self.cfg)

        pkgs = discover_built_packages(self.cfg.build_dir)
        self.assertEqual(len(pkgs), 1)
        by_mod = resolve_hosted_zip("/my-cool-mod.zip?ts=123", self.cfg.build_dir)
        by_id = resolve_hosted_zip("/my_cool_mod.zip", self.cfg.build_dir)
        self.assertIsNotNone(by_mod)
        self.assertIsNotNone(by_id)
        self.assertEqual(by_mod.sha256, art.sha256)
        self.assertEqual(by_id.sha256, art.sha256)
        self.assertIsNone(resolve_hosted_zip("/../secret.zip", self.cfg.build_dir))

        banner = format_serve_banner(pkgs, "127.0.0.1", 8765)
        self.assertIn("http://127.0.0.1:8765/my-cool-mod.zip", banner)
        self.assertIn("http://127.0.0.1:8765/my_cool_mod.zip", banner)

    def _build_sample_extract_zip(self, mod_name: str = "extract-mod") -> Path:
        scaffold_mod(mod_name, config=self.cfg, import_extensions=["json"])
        art = build_mod(mod_name, config=self.cfg)
        return art.zip_path

    def test_safe_extract_zip_permission_error_fallback_when_dest_missing(self) -> None:
        zip_path = self._build_sample_extract_zip("extract-missing")
        dest_dir = self.case_dir / "missing_dest"
        self.assertFalse(dest_dir.exists())

        with mock.patch(
            "fuvtt_devtools.deployer.os.replace",
            side_effect=PermissionError(13, "Access is denied"),
        ) as mock_replace:
            safe_extract_zip(zip_path, dest_dir)

        self.assertEqual(mock_replace.call_count, 4)
        self.assertTrue(dest_dir.is_dir())
        self.assertEqual(compute_directory_file_hashes(dest_dir), compute_zip_file_hashes(zip_path))
        leftover_tmps = list(dest_dir.parent.glob(f".{dest_dir.name}.tmp.*"))
        self.assertEqual(leftover_tmps, [])

    def test_safe_extract_zip_transient_permission_error_retry_succeeds(self) -> None:
        zip_path = self._build_sample_extract_zip("extract-retry")
        dest_dir = self.case_dir / "retry_dest"
        self.assertFalse(dest_dir.exists())

        real_replace = os.replace
        calls = 0

        def flaky_replace(src: Path | str, dst: Path | str) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise PermissionError(13, "Transient directory lock")
            real_replace(src, dst)

        with (
            mock.patch("fuvtt_devtools.deployer.os.replace", side_effect=flaky_replace) as mock_replace,
            mock.patch("fuvtt_devtools.deployer.shutil.copyfile", wraps=shutil.copyfile) as mock_copyfile,
        ):
            safe_extract_zip(zip_path, dest_dir)

        self.assertEqual(mock_replace.call_count, 2)
        mock_copyfile.assert_not_called()
        self.assertTrue(dest_dir.is_dir())
        self.assertEqual(compute_directory_file_hashes(dest_dir), compute_zip_file_hashes(zip_path))
        leftover_tmps = list(dest_dir.parent.glob(f".{dest_dir.name}.tmp.*"))
        self.assertEqual(leftover_tmps, [])

    def test_safe_extract_zip_permission_error_fallback_when_dest_exists(self) -> None:
        zip_path = self._build_sample_extract_zip("extract-exists")
        dest_dir = self.case_dir / "existing_dest"
        (dest_dir / "lib").mkdir(parents=True, exist_ok=True)
        (dest_dir / "stale.txt").write_bytes(b"stale-content")
        (dest_dir / "lib" / "old.gd").write_bytes(b"extends RefCounted\n")

        with mock.patch(
            "fuvtt_devtools.deployer.os.replace",
            side_effect=PermissionError(13, "Access is denied"),
        ) as mock_replace:
            safe_extract_zip(zip_path, dest_dir)

        self.assertEqual(mock_replace.call_count, 4)
        self.assertFalse((dest_dir / "stale.txt").exists())
        self.assertFalse((dest_dir / "lib" / "old.gd").exists())
        self.assertEqual(compute_directory_file_hashes(dest_dir), compute_zip_file_hashes(zip_path))
        leftover_tmps = list(dest_dir.parent.glob(f".{dest_dir.name}.tmp.*"))
        self.assertEqual(leftover_tmps, [])


class ClientInspectorTests(BaseDevtoolsTestCase):
    def _create_synthetic_git_repo(self, version: str = "0.0.56") -> Path:
        repo = self.fake_fus_repo
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "TestBot"], check=True)

        (repo / "project.godot").write_bytes(
            f'[application]\nconfig/name="FuVTT"\nconfig/version="{version}"\n'.encode("utf-8")
        )
        (repo / "Practice.csproj").write_bytes(b"<Project Sdk=\"Godot.NET.Sdk/4.8.0-beta.1\"/>\n")
        (repo / "services" / "plugins").mkdir(parents=True, exist_ok=True)
        (repo / "services" / "plugins" / "PluginPackageJob.cs").write_bytes(b"// v1\n")
        (repo / "services" / "plugins" / "session_plugins.gd").write_bytes(b"extends Node\n")
        (repo / "plugin_packages" / "fobr_world_import").mkdir(parents=True, exist_ok=True)
        (repo / "plugin_packages" / "fobr_world_import" / "plugin.json").write_bytes(
            json.dumps(
                {
                    "schema": "fus.session-plugin.v1",
                    "host_api": 1,
                    "scope": "session",
                    "id": "fobr_world_import",
                    "version": "0.5.1",
                }
            ).encode("utf-8")
        )
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "initial"], check=True)
        return repo

    def test_synthetic_embedded_pck_external_files_and_snapshot_diff(self) -> None:
        pck_files: dict[str, bytes] = {
            "res://data/build_identity.json": json.dumps(
                {"version": "v0.0.56", "commit": "80c36de", "build-date": "2026-11-19", "dirty": "false"}
            ).encode("utf-8"),
            "res://plugin_packages/fobr-world-import.zip": _make_mock_fobr_zip(host_api=1),
        }
        for idx, rel_path in enumerate(CONTRACT_WATCH_FILES):
            pck_files[f"res://{rel_path}"] = f"GDC_BYTECODE_V1_{idx}".encode("utf-8")

        fake_exe = self.fake_steam_dir / "FUS.exe"
        fake_exe.parent.mkdir(parents=True, exist_ok=True)
        fake_exe.write_bytes(build_synthetic_embedded_pck_exe(pck_files, engine_version=(4, 8, 0)))

        # Seed external Practice.dll & FUS_Data/.fus-storage.json
        dll_path = self.fake_steam_dir / Path(*STEAM_EXTERNAL_PRACTICE_DLL_REL.split("/"))
        dll_path.parent.mkdir(parents=True, exist_ok=True)
        dll_path.write_bytes(b"FAKE_PRACTICE_DLL_V1")
        storage_path = self.fake_steam_dir / Path(*STEAM_EXTERNAL_STORAGE_JSON_REL.split("/"))
        storage_path.parent.mkdir(parents=True, exist_ok=True)
        storage_path.write_bytes(json.dumps({"format": "fus.practice.data/1", "profile_schema": 1}).encode("utf-8"))

        parsed = parse_embedded_pck(fake_exe)
        self.assertEqual(parsed.pack_format, 4)
        self.assertEqual(len(parsed.entries), len(pck_files))

        res1 = inspect_client(self.cfg, extract=True, source="steam")
        self.assertEqual(res1.extracted_files_count, len(pck_files))
        self.assertFalse(res1.diff.has_previous)
        self.assertTrue(res1.snapshot["external_files"][STEAM_EXTERNAL_PRACTICE_DLL_REL]["exists"])
        self.assertEqual(
            res1.snapshot["external_files"][STEAM_EXTERNAL_STORAGE_JSON_REL]["format"],
            "fus.practice.data/1",
        )
        self.assertNotIn("FakeSteam", json.dumps(res1.snapshot))

        res2 = inspect_client(self.cfg, extract=False, source="steam")
        self.assertTrue(res2.diff.is_clean)

        # Modify Practice.dll & import_bridge.gdc -> drift detected
        dll_path.write_bytes(b"FAKE_PRACTICE_DLL_V2_UPDATED")
        pck_files["res://data/build_identity.json"] = json.dumps(
            {"version": "v0.0.57", "commit": "3f20e8e", "build-date": "2026-11-20", "dirty": "false"}
        ).encode("utf-8")
        pck_files["res://scenes/session/plugins/import_bridge.gdc"] = b"GDC_BYTECODE_V2_MODIFIED"
        fake_exe.write_bytes(build_synthetic_embedded_pck_exe(pck_files, engine_version=(4, 8, 0)))

        res3 = inspect_client(self.cfg, extract=True, source="steam")
        self.assertFalse(res3.diff.is_clean)
        self.assertEqual(res3.diff.client_version_change, {"from": "v0.0.56", "to": "v0.0.57"})
        self.assertEqual([c["path"] for c in res3.diff.changed_contract_files], ["scenes/session/plugins/import_bridge.gdc"])
        self.assertEqual([c["path"] for c in res3.diff.changed_external_files], [STEAM_EXTERNAL_PRACTICE_DLL_REL])

    def test_dual_source_steam_plus_git_inspection_and_diff(self) -> None:
        repo = self._create_synthetic_git_repo(version="0.0.56")
        pck_files: dict[str, bytes] = {
            "res://data/build_identity.json": json.dumps(
                {"version": "v0.0.57", "commit": "3f20e8e", "build-date": "2026-11-20", "dirty": "false"}
            ).encode("utf-8"),
            "res://plugin_packages/fobr-world-import.zip": _make_mock_fobr_zip(host_api=1),
        }
        for idx, rel_path in enumerate(CONTRACT_WATCH_FILES):
            pck_files[f"res://{rel_path}"] = f"GDC_{idx}".encode("utf-8")

        fake_exe = self.fake_steam_dir / "FUS.exe"
        fake_exe.parent.mkdir(parents=True, exist_ok=True)
        fake_exe.write_bytes(build_synthetic_embedded_pck_exe(pck_files))

        dual_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={"FUS_REPO_DIR": str(repo), "FUS_SOURCE_REF": "HEAD"},
        )
        res1 = inspect_client(dual_cfg, extract=True, source="both")
        self.assertEqual(res1.snapshot["git_source"]["version"], "v0.0.56")
        self.assertEqual(res1.snapshot["git_source"]["repo"], "<FUS_REPO_DIR>")
        report_txt = format_inspection_report(res1, dual_cfg)
        self.assertIn("版本代差对照: Steam 线上包 v0.0.57 (3f20e8e) vs Git HEAD v0.0.56", report_txt)
        self.assertNotIn("FakeFusRepo", report_txt)

        # Commit a change to PluginPackageJob.cs in synthetic git repo -> drift detected on 2nd run
        (repo / "services" / "plugins" / "PluginPackageJob.cs").write_bytes(b"// v2 contract change\n")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "update job"], check=True)

        res2 = inspect_client(dual_cfg, extract=False, source="both")
        self.assertFalse(res2.diff.is_clean)
        self.assertEqual(
            [c["path"] for c in res2.diff.changed_git_files],
            ["services/plugins/PluginPackageJob.cs"],
        )

    def test_git_only_source_inspection_and_report_formatting(self) -> None:
        repo = self._create_synthetic_git_repo(version="0.0.56")
        git_cfg = load_config(
            self.ws_root,
            env_file=self.ws_root / "missing.env",
            environ={"FUS_REPO_DIR": str(repo), "FUS_SOURCE_REF": "HEAD"},
        )
        res = inspect_client(git_cfg, source="git")
        self.assertEqual(res.snapshot["inspect_mode"], "git")
        self.assertEqual(res.snapshot["git_source"]["version"], "v0.0.56")
        self.assertTrue(res.snapshot["git_source"]["watch_files"]["services/plugins/PluginPackageJob.cs"]["exists"])
        text = format_inspection_report(res, git_cfg)
        self.assertIn("巡检模式: git", text)
        self.assertIn("services/plugins/PluginPackageJob.cs", text)

    def test_real_workspace_extracted_pck_if_present(self) -> None:
        real_extracted = WORKSPACE_ROOT / "build" / "extracted_pck"
        if not real_extracted.is_dir():
            self.skipTest("Workspace build/extracted_pck not present")

        temp_snap = self.cfg.cache_dir / "real_pck_snapshot.json"
        res = inspect_client(
            self.cfg,
            extract=False,
            extracted_dir=real_extracted,
            snapshot_path=temp_snap,
            source="steam",
        )
        ver = res.snapshot["build_identity"]["version"]
        self.assertRegex(ver, r"^v\d+\.\d+\.\d+")
        self.assertEqual(res.snapshot["builtin_plugin"]["manifest"]["schema"], "fus.session-plugin.v1")
        self.assertEqual(res.snapshot["builtin_plugin"]["manifest"]["host_api"], 1)
        for rel_path in CONTRACT_WATCH_FILES:
            self.assertTrue(
                res.snapshot["contract_files"][rel_path]["exists"],
                msg=f"Expected contract file {rel_path} to exist in build/extracted_pck",
            )

    def test_watchlists_parity_and_no_duplicates(self) -> None:
        self.assertEqual(len(CONTRACT_WATCH_FILES), len(set(CONTRACT_WATCH_FILES)))
        self.assertEqual(len(GIT_PRACTICE_WATCH_FILES), len(set(GIT_PRACTICE_WATCH_FILES)))
        self.assertGreaterEqual(len(CONTRACT_WATCH_FILES), 45)
        self.assertGreaterEqual(len(GIT_PRACTICE_WATCH_FILES), 46)

        expected_pairs = (
            "scenes/extension/feature_manager",
            "scenes/entities/entity_state_codec",
            "scenes/entities/board_token",
            "scenes/desktop/layout/desktop_panel_host",
            "services/diagnostic_logger",
            "modules/simple_fog/fog_config",
            "modules/drawing/text_ink",
            "modules/checklist/checklist",
            "modules/backpack/comp_backpack",
            "modules/campaign_time/feature",
            "modules/dnd_opportunity/feature",
            "scenes/candidates/entity_notes/comp_entity_note",
        )
        pck_set = set(CONTRACT_WATCH_FILES)
        git_set = set(GIT_PRACTICE_WATCH_FILES)
        for base in expected_pairs:
            self.assertIn(f"{base}.gdc", pck_set)
            self.assertIn(f"{base}.gd", git_set)

    def test_git_drift_detected_on_newly_added_watchlist_files(self) -> None:
        repo = self._create_synthetic_git_repo(version="0.0.60")
        for rel in ("scenes/extension/feature_manager.gd", "modules/drawing/text_ink.gd"):
            target = repo / Path(*rel.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"extends RefCounted\n# v1\n")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "add contracts"], check=True)

        git_cfg = load_config(
            self.ws_root,
            env_file=self.ws_root / "missing.env",
            environ={"FUS_REPO_DIR": str(repo), "FUS_SOURCE_REF": "HEAD"},
        )
        res1 = inspect_client(git_cfg, source="git")
        self.assertFalse(res1.diff.has_previous)
        self.assertTrue(res1.snapshot["git_source"]["watch_files"]["modules/drawing/text_ink.gd"]["exists"])

        (repo / "modules" / "drawing" / "text_ink.gd").write_bytes(b"extends RefCounted\n# v2\n")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "update text_ink"], check=True)

        res2 = inspect_client(git_cfg, source="git")
        self.assertFalse(res2.diff.is_clean)
        self.assertEqual(
            [c["path"] for c in res2.diff.changed_git_files],
            ["modules/drawing/text_ink.gd"],
        )


class HostVerifierTests(BaseDevtoolsTestCase):
    def test_analyze_godot_logs_detects_script_errors_and_leaks(self) -> None:
        clean_log = (
            "Godot Engine v4.8.beta1.mono\n"
            "FUVTT_VERIFY_HOST PASS checks=18 scripts=3\n"
        )
        self.assertEqual(analyze_godot_logs(clean_log), [])

        dirty_log = (
            "ERROR: .NET: Assemblies not found\n"
            "SCRIPT ERROR: Parse Error: Unexpected token\n"
            "ERROR: Failed loading resource: res://pkg/entry.gd\n"
            "WARNING: 2 ObjectDB instances leaked at exit\n"
        )
        findings = analyze_godot_logs(dirty_log)
        self.assertEqual(len(findings), 4)

    def test_analyze_godot_logs_catches_fatal_and_unicode_parse_error(self) -> None:
        findings = analyze_godot_logs(
            "FATAL: Assertion failed\n"
            "Unicode parsing error, some characters were replaced\n"
            "WARNING: 1 resources still in use at exit\n"
        )
        self.assertEqual(len(findings), 3)

    def test_prepare_probe_workspace_and_mock_runner_pass_and_fail(self) -> None:
        scaffold_mod("probe-demo", config=self.cfg, import_extensions=["uvtt"])
        art = build_mod("probe-demo", config=self.cfg)
        ev_dir = self.cfg.build_dir / "probe-demo" / "verify_evidence" / "unit_test_prep"
        paths = prepare_probe_workspace(
            zip_path=art.zip_path,
            plugin_manifest=art.plugin_manifest,
            evidence_dir=ev_dir,
        )
        self.assertTrue((paths["probe_project"] / "project.godot").is_file())
        self.assertTrue((paths["probe_project"] / "headless_probe.gd").is_file())
        self.assertTrue((paths["pkg_dir"] / "plugin.json").is_file())
        self.assertTrue((paths["pkg_dir"] / "lib" / "fu_sdk" / "v1.gd").is_file())
        self.assertTrue(paths["sample"].is_file())
        self.assertTrue(paths["sample"].name.endswith(".uvtt"))

        verify_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={"GODOT_BIN": str(self.fake_godot_bin)},
        )

        # Simulated PASS runner
        def _pass_runner(cmd, *, cwd, env, timeout_seconds):
            self.assertIn("--headless", cmd)
            self.assertIn("isolated_env", env["APPDATA"])
            self.assertEqual(env["GODOT_SILENCE_ROOT_WARNING"], "1")
            report_arg = [a for a in cmd if a.startswith("--report=")][0].split("=", 1)[1]
            Path(report_arg).write_text(
                json.dumps(
                    {
                        "ok": True,
                        "passed_checks": 24,
                        "failures": [],
                        "loaded_scripts": ["res://pkg/entry.gd", "res://pkg/lib/fu_sdk/v1.gd"],
                        "warnings": [],
                        "entity_count": 2,
                        "serialized_bytes": 512,
                        "sdk_probe": {
                            "sdk_bundled": True,
                            "sdk_version": "1.3.0",
                            "log_bus_ok": True,
                            "module_registry_ok": True,
                            "plugin_sdks_resolved": 23,
                        },
                    }
                ),
                encoding="utf-8",
            )
            return 0, "FUVTT_VERIFY_HOST PASS checks=24\n", "", False

        pass_res = verify_mod_with_host("probe-demo", config=verify_cfg, runner=_pass_runner)
        self.assertTrue(pass_res.ok)
        self.assertEqual(pass_res.passed_checks, 24)
        self.assertEqual(pass_res.entity_count, 2)
        self.assertEqual(pass_res.serialized_bytes, 512)
        self.assertTrue(pass_res.sdk_probe.get("sdk_bundled"))
        self.assertTrue(pass_res.sdk_probe.get("log_bus_ok"))
        self.assertTrue(pass_res.sdk_probe.get("module_registry_ok"))
        self.assertEqual(pass_res.sdk_probe.get("plugin_sdks_resolved"), 23)

        # Simulated FAIL runner when host.warnings cap is exceeded
        def _warn_cap_fail_runner(cmd, *, cwd, env, timeout_seconds):
            report_arg = [a for a in cmd if a.startswith("--report=")][0].split("=", 1)[1]
            Path(report_arg).write_text(
                json.dumps(
                    {
                        "ok": False,
                        "passed_checks": 18,
                        "failures": ["host.warnings count <= 100 (actual=101)"],
                    }
                ),
                encoding="utf-8",
            )
            return 1, "FUVTT_VERIFY_HOST FAIL checks=18 failures=1\n", "", False

        cap_res = verify_mod_with_host("probe-demo", config=verify_cfg, runner=_warn_cap_fail_runner)
        self.assertFalse(cap_res.ok)
        self.assertIn("host.warnings count <= 100 (actual=101)", cap_res.failures)

        # Simulated FAIL runner with SCRIPT ERROR in stderr even if report says ok
        def _dirty_log_runner(cmd, *, cwd, env, timeout_seconds):
            report_arg = [a for a in cmd if a.startswith("--report=")][0].split("=", 1)[1]
            Path(report_arg).write_text(json.dumps({"ok": True, "passed_checks": 10, "failures": []}), encoding="utf-8")
            return 0, "", "SCRIPT ERROR: simulated compile error\n", False

        fail_res = verify_mod_with_host("probe-demo", config=verify_cfg, runner=_dirty_log_runner)
        self.assertFalse(fail_res.ok)
        self.assertEqual(len(fail_res.log_errors), 1)

    def test_prepare_probe_workspace_synthetic_samples_for_zip_fup_and_text_extensions(self) -> None:
        scaffold_mod("probe-zip-demo", config=self.cfg, import_extensions=["zip", "json"])
        zip_art = build_mod("probe-zip-demo", config=self.cfg)
        zip_ev = self.cfg.build_dir / "probe-zip-demo" / "verify_evidence" / "unit_zip"
        zip_paths = prepare_probe_workspace(
            zip_path=zip_art.zip_path,
            plugin_manifest=zip_art.plugin_manifest,
            evidence_dir=zip_ev,
        )
        self.assertEqual(zip_paths["sample"].name, "synthetic_sample.zip")
        self.assertTrue(zipfile.is_zipfile(zip_paths["sample"]))
        with zipfile.ZipFile(zip_paths["sample"], "r") as zf:
            names = set(zf.namelist())
            self.assertTrue({"world.json", "data/scenes.db", "data/actors.db", "sample.json"}.issubset(names))
            world_data = json.loads(zf.read("world.json").decode("utf-8"))
            self.assertTrue(world_data.get("fu_vtt_verify_host_sample"))
            self.assertEqual(world_data.get("id"), "verify_host_sample")
            self.assertEqual(world_data.get("name"), "verify_host_sample")
            self.assertEqual(world_data.get("system"), "dnd5e")
            self.assertEqual(zf.read("data/scenes.db"), b"")
            self.assertEqual(zf.read("data/actors.db"), b"")
            self.assertEqual(json.loads(zf.read("sample.json").decode("utf-8")), {"fu_vtt_verify_host_sample": True})

        scaffold_mod("probe-fup-demo", config=self.cfg, import_extensions=["fup"])
        fup_art = build_mod("probe-fup-demo", config=self.cfg)
        fup_ev = self.cfg.build_dir / "probe-fup-demo" / "verify_evidence" / "unit_fup"
        fup_paths = prepare_probe_workspace(
            zip_path=fup_art.zip_path,
            plugin_manifest=fup_art.plugin_manifest,
            evidence_dir=fup_ev,
        )
        self.assertEqual(fup_paths["sample"].name, "synthetic_sample.fup")
        self.assertTrue(zipfile.is_zipfile(fup_paths["sample"]))
        with zipfile.ZipFile(fup_paths["sample"], "r") as zf:
            self.assertTrue({"plugin.json", "sample.json"}.issubset(set(zf.namelist())))
            fup_manifest = json.loads(zf.read("plugin.json").decode("utf-8"))
            self.assertEqual(fup_manifest.get("schema"), "fus.session-plugin.v1")
            self.assertEqual(fup_manifest.get("id"), "synthetic_sample")
            self.assertEqual(json.loads(zf.read("sample.json").decode("utf-8")), {"fu_vtt_verify_host_sample": True})

        scaffold_mod("probe-json-demo", config=self.cfg, import_extensions=["json", "log"])
        json_art = build_mod("probe-json-demo", config=self.cfg)
        json_ev = self.cfg.build_dir / "probe-json-demo" / "verify_evidence" / "unit_json"
        json_paths = prepare_probe_workspace(
            zip_path=json_art.zip_path,
            plugin_manifest=json_art.plugin_manifest,
            evidence_dir=json_ev,
        )
        self.assertEqual(json_paths["sample"].name, "synthetic_sample.json")
        self.assertFalse(zipfile.is_zipfile(json_paths["sample"]))
        self.assertEqual(json.loads(json_paths["sample"].read_text(encoding="utf-8")), {"fu_vtt_verify_host_sample": True})

        fvtt_json_ev = self.cfg.build_dir / "probe-json-demo" / "verify_evidence" / "unit_fvtt_json"
        fvtt_json_paths = prepare_probe_workspace(
            zip_path=json_art.zip_path,
            plugin_manifest={"id": "fvtt_world_importer", "import_extensions": ["json", "zip"]},
            evidence_dir=fvtt_json_ev,
        )
        self.assertEqual(fvtt_json_paths["sample"].name, "world.json")
        self.assertTrue((fvtt_json_paths["sample"].parent / "data" / "scenes.db").is_file())
        self.assertTrue((fvtt_json_paths["sample"].parent / "data" / "actors.db").is_file())
        self.assertEqual(
            json.loads(fvtt_json_paths["sample"].read_text(encoding="utf-8")).get("id"),
            "verify_host_sample",
        )

    def test_real_godot_verify_host_on_workspace_template_if_available(self) -> None:
        real_cfg = load_config(WORKSPACE_ROOT)
        if real_cfg.godot_bin is None or not real_cfg.godot_bin.is_file():
            self.skipTest("GODOT_BIN not configured or unavailable in this environment")
        try:
            probe_ver = subprocess.run(
                [str(real_cfg.godot_bin), "--headless", "--quit", "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self.skipTest("GODOT_BIN cannot be executed inside current sandbox")
        if probe_ver.returncode != 0:
            self.skipTest(f"GODOT_BIN --version returned {probe_ver.returncode}")

        # Run verify-host in an isolated temporary build_dir so we don't leave test debris in build/_template
        iso_cfg = WorkspaceConfig(
            workspace_root=WORKSPACE_ROOT.resolve(),
            mods_dir=WORKSPACE_ROOT / "mods",
            sdk_dir=WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk",
            build_dir=(self.case_dir / "iso_build").resolve(),
            cache_dir=(self.case_dir / "iso_cache").resolve(),
            fuvtt_install_dir=real_cfg.fuvtt_install_dir,
            fus_repo_dir=real_cfg.fus_repo_dir,
            fus_source_ref=real_cfg.fus_source_ref,
            godot_bin=real_cfg.godot_bin,
        )
        res = verify_mod_with_host("_template", config=iso_cfg)
        self.assertTrue(
            res.ok,
            msg=f"Real Godot verify-host failed: failures={res.failures}, log_errors={res.log_errors}",
        )
        self.assertGreaterEqual(len(res.loaded_scripts), 36)
        self.assertGreater(res.serialized_bytes, 0)
        self.assertTrue(res.sdk_probe.get("sdk_bundled"))
        self.assertTrue(res.sdk_probe.get("log_bus_ok"))
        self.assertTrue(res.sdk_probe.get("module_registry_ok"))
        self.assertEqual(res.sdk_probe.get("plugin_sdks_resolved"), 23)

        real_sdk_dir = WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk"
        for sdk_file in real_sdk_dir.rglob("*.gd"):
            rel = sdk_file.relative_to(real_sdk_dir).as_posix()
            self.assertIn(f"res://pkg/lib/fu_sdk/{rel}", res.loaded_scripts)

    def test_real_godot_verify_host_on_sdk_log_console_if_available(self) -> None:
        real_cfg = load_config(WORKSPACE_ROOT)
        if real_cfg.godot_bin is None or not real_cfg.godot_bin.is_file():
            self.skipTest("GODOT_BIN not configured or unavailable in this environment")
        try:
            probe_ver = subprocess.run(
                [str(real_cfg.godot_bin), "--headless", "--quit", "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self.skipTest("GODOT_BIN cannot be executed inside current sandbox")
        if probe_ver.returncode != 0:
            self.skipTest(f"GODOT_BIN --version returned {probe_ver.returncode}")

        iso_cfg = WorkspaceConfig(
            workspace_root=WORKSPACE_ROOT.resolve(),
            mods_dir=WORKSPACE_ROOT / "mods",
            sdk_dir=WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk",
            build_dir=(self.case_dir / "iso_console_build").resolve(),
            cache_dir=real_cfg.cache_dir,
            fuvtt_install_dir=real_cfg.fuvtt_install_dir,
            fus_repo_dir=real_cfg.fus_repo_dir,
            fus_source_ref=real_cfg.fus_source_ref,
            godot_bin=real_cfg.godot_bin,
        )
        res = verify_mod_with_host(
            "sdk-log-console",
            config=iso_cfg,
            fus_repo="auto" if (real_cfg.fus_repo_dir and real_cfg.fus_repo_dir.is_dir()) else None,
        )
        self.assertTrue(
            res.ok,
            msg=f"Real Godot verify-host failed on sdk-log-console: failures={res.failures}, log_errors={res.log_errors}",
        )
        self.assertEqual(res.schema, "fus.desktop-module.v1")
        self.assertEqual(res.plugin_id, "sdk_log_console")
        self.assertEqual(res.log_errors, [])
        self.assertGreaterEqual(res.entity_count, 1)
        self.assertEqual(res.sdk_probe.get("sdk_version"), "2.0.0")
        self.assertEqual(
            res.sdk_probe.get("runtime_v2_path"),
            "res://mods/sdk_log_console/lib/fu_runtime/v2.gd",
        )
        self.assertIn("res://pkg/entry.gd", res.loaded_scripts)
        self.assertIn("res://mods/sdk_log_console/module.gd", res.loaded_scripts)
        self.assertIn("res://mods/sdk_log_console/lib/fu_runtime/v2.gd", res.loaded_scripts)
        if real_cfg.fus_repo_dir and real_cfg.fus_repo_dir.is_dir():
            self.assertTrue(res.host_contract_probe.get("ok"), msg=res.host_contract_probe)

    def test_real_godot_verify_host_exercises_upgraded_fu_sdk_v1_1_features(self) -> None:
        real_cfg = load_config(WORKSPACE_ROOT)
        if real_cfg.godot_bin is None or not real_cfg.godot_bin.is_file():
            self.skipTest("GODOT_BIN not configured or unavailable in this environment")
        try:
            probe_ver = subprocess.run(
                [str(real_cfg.godot_bin), "--headless", "--quit", "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self.skipTest("GODOT_BIN cannot be executed inside current sandbox")
        if probe_ver.returncode != 0:
            self.skipTest(f"GODOT_BIN --version returned {probe_ver.returncode}")

        # Build a temporary high-level SDK stress plugin inside isolated case_dir (never touching workspace mods/)
        iso_mods = self.case_dir / "iso_mods"
        iso_mod_dir = iso_mods / "sdk-stress"
        iso_mod_dir.mkdir(parents=True, exist_ok=True)
        stress_manifest = {
            "schema": "fus.session-plugin.v1",
            "host_api": 1,
            "scope": "session",
            "id": "sdk_stress",
            "version": "0.1.0",
            "name": "SDK Stress",
            "description": "Tests multi-floor, 5 obstacle kinds with holes, degenerate ring, and component attachment.",
            "entry": "entry.gd",
            "import_extensions": ["fusstress"],
            "settings": [],
        }
        (iso_mod_dir / "plugin.json").write_bytes(
            (json.dumps(stress_manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        )
        stress_entry = """extends RefCounted

const _SDK_PACKAGED_REL_PATH: String = "lib/fu_sdk/v1.gd"

func _create_sdk() -> RefCounted:
\tvar self_script := get_script() as Script
\tvar sdk_script: Script = load(self_script.resource_path.get_base_dir().path_join(_SDK_PACKAGED_REL_PATH)) as Script
\treturn sdk_script.new() if sdk_script != null else null

func inspect_import(path: String, options: Dictionary, host: RefCounted) -> Dictionary:
\tvar sdk := _create_sdk()
\tvar session = sdk.create_session(host, options)
\treturn session.ok_inspect(path, {"records": 8, "unsupported": 0}, {})

func prepare_import(path: String, options: Dictionary, host: RefCounted) -> Dictionary:
\tvar sdk := _create_sdk()
\tvar session = sdk.create_session(host, options)
\tvar builder = sdk.create_world_builder(session, 150.0)
\tvar init_res: Dictionary = builder.setup(session, 150.0)
\tif not bool(init_res.get("ok", false)):
\t\treturn init_res
\tvar f2_uid: String = builder.add_floor("2F", Color(0.3, 0.5, 0.7), true)
\tif not f2_uid.is_empty():
\t\tbuilder.set_active_floor(f2_uid)
\tbuilder.add_layer("触发区", "area")
\tvar outer := [Vector2(-100, -100), Vector2(100, -100), Vector2(100, 100), Vector2(-100, 100)]
\tvar hole := [Vector2(-30, -30), Vector2(30, -30), Vector2(30, 30), Vector2(-30, 30)]
\tvar degen := [Vector2(0, 0), Vector2(10, 0)]
\tbuilder.add_wall("w1", "带孔墙", Vector2(0, 0), [{"outer": outer, "holes": [hole]}, degen])
\tbuilder.add_air_cutout("a1", "挑空", Vector2(200, 0), [outer])
\tbuilder.add_door("d1", "木门", Vector2(300, 0), [outer], false)
\tbuilder.add_window("win1", "窗户", Vector2(400, 0), [outer])
\tbuilder.add_glass_wall("g1", "玻璃幕墙", Vector2(500, 0), [outer])
\tbuilder.add_text_pin("tp1", "大厅说明", Vector2(100, 100), "主厅备注")
\tvar tok_id: String = builder.add_token("hero1", "勇者", Vector2(50, 50), Vector2(64, 64), "user://bad.png", 0.0, Vector2.ONE, false)
\tbuilder.attach_simple_vision(tok_id, 300.0)
\tbuilder.set_module_state("custom_test", 1, {"enabled": true})
\tbuilder.finish_geometry_preview()
\treturn builder.build_result(8, 1)
"""
        (iso_mod_dir / "entry.gd").write_bytes(stress_entry.encode("utf-8"))

        iso_cfg = WorkspaceConfig(
            workspace_root=WORKSPACE_ROOT.resolve(),
            mods_dir=iso_mods,
            sdk_dir=WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk",
            build_dir=(self.case_dir / "iso_stress_build").resolve(),
            cache_dir=(self.case_dir / "iso_stress_cache").resolve(),
            fuvtt_install_dir=real_cfg.fuvtt_install_dir,
            fus_repo_dir=real_cfg.fus_repo_dir,
            fus_source_ref=real_cfg.fus_source_ref,
            godot_bin=real_cfg.godot_bin,
        )
        res = verify_mod_with_host("sdk-stress", config=iso_cfg)
        self.assertTrue(
            res.ok,
            msg=f"SDK v1.1 stress verify-host failed: failures={res.failures}, log_errors={res.log_errors}",
        )
        self.assertEqual(res.entity_count, 7)
        self.assertGreaterEqual(len(res.warnings), 2)
        self.assertGreater(res.serialized_bytes, 0)


class CliEntrypointTests(BaseDevtoolsTestCase):
    def test_cli_end_to_end_workflow(self) -> None:
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            self.assertEqual(
                fuvtt_cli.main(["init", "cli-demo", "--name", "CLI 示例", "--ext", "uvtt"], config=self.cfg),
                0,
            )
            self.assertEqual(fuvtt_cli.main(["validate", "cli-demo"], config=self.cfg), 0)
            self.assertEqual(fuvtt_cli.main(["build", "cli-demo"], config=self.cfg), 0)
            self.assertEqual(fuvtt_cli.main(["sync", "cli-demo", "--dry-run"], config=self.cfg), 0)
            self.assertEqual(fuvtt_cli.main(["sync", "cli-demo"], config=self.cfg), 0)
            # Re-sync same version with modified script using --allow-same-version
            entry_p = self.ws_root / "mods" / "cli-demo" / "entry.gd"
            entry_p.write_bytes(entry_p.read_bytes() + b"\n# update\n")
            self.assertEqual(fuvtt_cli.main(["build", "cli-demo"], config=self.cfg), 0)
            self.assertEqual(
                fuvtt_cli.main(["sync", "cli-demo", "--allow-same-version"], config=self.cfg),
                0,
            )
        out = captured.getvalue()
        self.assertIn("<FUVTT_INSTALL_DIR>", out)
        self.assertNotIn("FakeSteam", out)
        self.assertIn("file_hashes=", out)


class Tier5DevtoolsAdversarialTests(BaseDevtoolsTestCase):
    def test_validator_rejects_ntfs_case_mismatch_double_slash_newline_and_multiline_fakes(self) -> None:
        res = scaffold_mod("adv-val", config=self.cfg, import_extensions=["json"])
        m_dir = res.target_dir
        manifest_path = m_dir / "plugin.json"
        base_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        # (a) Windows NTFS case mismatch on entry (Entry.gd on disk vs "entry.gd" in manifest)
        entry_orig = m_dir / "entry.gd"
        entry_tmp = m_dir / "_tmp_entry.gd"
        entry_upper = m_dir / "Entry.gd"
        entry_orig.rename(entry_tmp)
        entry_tmp.rename(entry_upper)
        rep_case = validate_mod_dir(m_dir, mod_name="adv-val", sdk_dir=self.cfg.sdk_dir)
        self.assertFalse(rep_case.ok)
        self.assertTrue(any("plugin_entry_missing" in e for e in rep_case.errors))
        entry_upper.rename(entry_tmp)
        entry_tmp.rename(entry_orig)

        # (b) Double-slash entry path "src//entry.gd"
        (m_dir / "src").mkdir(exist_ok=True)
        (m_dir / "src" / "entry.gd").write_bytes(entry_orig.read_bytes())
        bad_double = dict(base_manifest, entry="src//entry.gd")
        manifest_path.write_text(json.dumps(bad_double, indent=2), encoding="utf-8")
        rep_dbl = validate_mod_dir(m_dir, mod_name="adv-val", sdk_dir=self.cfg.sdk_dir)
        self.assertFalse(rep_dbl.ok)

        # (c) Trailing newline in regex-checked manifest fields (\Z vs $)
        for key, bad_val in (
            ("id", "adv_val\n"),
            ("version", "0.1.0\n"),
            ("import_extensions", ["json\n"]),
            ("entry", "entry.gd\n"),
        ):
            m_nl = dict(base_manifest)
            m_nl[key] = bad_val
            manifest_path.write_text(json.dumps(m_nl, indent=2), encoding="utf-8")
            rep_nl = validate_mod_dir(m_dir, mod_name="adv-val", sdk_dir=self.cfg.sdk_dir)
            self.assertFalse(rep_nl.ok, f"Expected trailing newline failure for {key}={bad_val!r}")

        # (d) description: null allowed per PluginPackageJob.cs:114
        m_null_desc = dict(base_manifest, description=None)
        manifest_path.write_text(json.dumps(m_null_desc, indent=2), encoding="utf-8")
        rep_null_desc = validate_mod_dir(m_dir, mod_name="adv-val", sdk_dir=self.cfg.sdk_dir)
        self.assertTrue(rep_null_desc.ok, f"Expected description=None ok: {rep_null_desc.errors}")

        # (e) Multiline string cannot fake extends RefCounted / hooks
        manifest_path.write_text(json.dumps(base_manifest, indent=2), encoding="utf-8")
        fake_gd = (
            "extends Node\n"
            'const FAKE = """\n'
            "extends RefCounted\n"
            "func inspect_import(p, o, h):\n"
            "func prepare_import(p, o, h):\n"
            '"""\n'
        )
        stripped = strip_gdscript_comments(fake_gd)
        self.assertNotIn("extends RefCounted", stripped)
        entry_orig.write_text(fake_gd, encoding="utf-8")
        rep_fake = validate_mod_dir(m_dir, mod_name="adv-val", sdk_dir=self.cfg.sdk_dir)
        self.assertFalse(rep_fake.ok)

        # (f) validate_zip_archive inspects plugin.json inside ZIP + exact case & syntax of entry
        bad_zip = self.case_dir / "bad_zip_manifest.zip"
        with zipfile.ZipFile(bad_zip, mode="w") as zf:
            zf.writestr("plugin.json", json.dumps(dict(base_manifest, schema="wrong", entry="Missing.gd")))
            zf.writestr("missing.gd", "extends RefCounted\nfunc inspect_import(p,o,h):\n\treturn {}\nfunc prepare_import(p,o,h):\n\treturn {}\n")
        z_errs = validate_zip_archive(bad_zip)
        self.assertTrue(any("plugin_host_api_incompatible" in e for e in z_errs))
        self.assertTrue(any("plugin_entry_missing" in e for e in z_errs))

        valid_entry_src = (
            "extends RefCounted\n"
            "func inspect_import(p, o, h):\n\treturn {}\n"
            "func prepare_import(p, o, h):\n\treturn {}\n"
        )
        for idx, bad_entry_manifest in enumerate(
            [
                {k: v for k, v in base_manifest.items() if k != "entry"},
                dict(base_manifest, entry=""),
                dict(base_manifest, entry="src//entry.gd"),
                dict(base_manifest, entry="../evil.gd"),
            ]
        ):
            bad_entry_zip = self.case_dir / f"bad_zip_entry_{idx}.zip"
            with zipfile.ZipFile(bad_entry_zip, mode="w") as zf:
                zf.writestr("plugin.json", json.dumps(bad_entry_manifest))
                zf.writestr("entry.gd", valid_entry_src)
            ze = validate_zip_archive(bad_entry_zip)
            self.assertTrue(
                any("invalid_plugin_entry" in e for e in ze),
                msg=f"Expected invalid_plugin_entry for {bad_entry_manifest.get('entry', '<missing>')!r}, got {ze}",
            )

        # (g) strip_gdscript_comments handles Godot 4 raw strings r"..." / r'...' / r"""..."""
        # Godot 4 raw strings honor `\` delimiter escapes (e.g., r"foo\\", r"foo\"", r"""multi\\""").
        raw_str_gd = (
            'const RAW_WIN := r"foo\\\\"\n'
            'const RAW_DQ := r"foo\\""\n'
            "const RAW_SQ := r'bar\\\\'\n"
            "const RAW_SQ_ESC := r'bar\\''\n"
            'const RAW_TRICK := r"\\"" + " class_name FakeClass"\n'
            'const RAW_MULTI := r"""multi\\\\"""\n'
            "extends RefCounted\n"
            "class_name RealCheck\n"
            "func inspect_import(p, o, h):\n\treturn {}\n"
            "func prepare_import(p, o, h):\n\treturn {}\n"
        )
        stripped_raw = strip_gdscript_comments(raw_str_gd)
        self.assertIn("extends RefCounted", stripped_raw)
        self.assertIn("class_name RealCheck", stripped_raw)
        self.assertNotIn("FakeClass", stripped_raw)
        self.assertNotIn("class_name FakeClass", stripped_raw)

        # (h) Raw-string backslash-quote bypass payloads must stay blanked and fail validation
        raw_single_trick = 'extends RefCounted\nconst S := r"\\"" + " class_name FakeClass"\n'
        stripped_single_trick = strip_gdscript_comments(raw_single_trick)
        self.assertIn("extends RefCounted", stripped_single_trick)
        self.assertNotIn("FakeClass", stripped_single_trick)
        self.assertNotIn("class_name", stripped_single_trick)

        raw_multiline_bypass = (
            "extends Node\n"
            'const S := r"""hello \\"""\n'
            "extends RefCounted\n"
            "func inspect_import(p, o, h): return {}\n"
            "func prepare_import(p, o, h): return {}\n"
            '"""\n'
        )
        stripped_bypass = strip_gdscript_comments(raw_multiline_bypass)
        self.assertNotIn("extends RefCounted", stripped_bypass)
        self.assertNotIn("inspect_import", stripped_bypass)
        self.assertNotIn("prepare_import", stripped_bypass)
        entry_orig.write_text(raw_multiline_bypass, encoding="utf-8")
        rep_raw_bypass = validate_mod_dir(m_dir, mod_name="adv-val", sdk_dir=self.cfg.sdk_dir)
        self.assertFalse(rep_raw_bypass.ok)

    def test_deployer_stale_zip_on_delete_safe_extract_limits_registry_and_dotenv(self) -> None:
        # (a) Deleted source file invalidates cached artifact
        res = scaffold_mod("stale-del-mod", config=self.cfg, import_extensions=["json"])
        helper = res.target_dir / "src" / "helper.gd"
        helper.parent.mkdir(parents=True, exist_ok=True)
        helper.write_text("extends RefCounted\n", encoding="utf-8")
        sync1 = sync_mod("stale-del-mod", config=self.cfg)
        self.assertTrue(sync1.rebuilt)
        helper.unlink()
        sync2 = sync_mod("stale-del-mod", config=self.cfg, allow_same_version=True)
        self.assertTrue(sync2.rebuilt)
        self.assertFalse((sync2.package_dir / "src" / "helper.gd").exists())
        built_zip = self.cfg.build_dir / "stale-del-mod" / "stale-del-mod.zip"
        with zipfile.ZipFile(built_zip, "r") as zf:
            self.assertNotIn("src/helper.gd", zf.namelist())

        # (b) safe_extract_zip enforces 2..1000 entry count and 256 MiB expanded limit
        one_zip = self.case_dir / "one_entry_deploy.zip"
        with zipfile.ZipFile(one_zip, mode="w") as zf:
            zf.writestr("plugin.json", "{}")
        with self.assertRaises(DeployError):
            safe_extract_zip(one_zip, self.case_dir / "extract_one")

        bomb_zip = self.case_dir / "bomb_275m.zip"
        chunk = b"\x00" * (1024 * 1024)
        with zipfile.ZipFile(bomb_zip, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("plugin.json", "{}")
            for i in range(11):
                zf.writestr(f"blob_{i}.bin", chunk * 25)
        with self.assertRaises(DeployError):
            safe_extract_zip(bomb_zip, self.case_dir / "extract_bomb")

        # (c) merge_registry_plugin_entry rejects version != 1
        with self.assertRaises(DeployError):
            merge_registry_plugin_entry(
                {"version": 2, "plugins": {}},
                plugin_id="bad_reg",
                plugin_manifest={"id": "bad_reg", "version": "0.1.0", "name": "Bad", "settings": []},
                sha256="a" * 64,
                file_hashes={},
            )

        # (d) parse_dotenv_file raises ConfigError on non-UTF-8 bytes and BOM-less UTF-16LE (NUL bytes)
        bad_env = self.case_dir / "bad_gbk.env"
        bad_env.write_bytes("KEY=\xc4\xe3\xba\xc3\n".encode("latin-1"))
        with self.assertRaises(ConfigError):
            parse_dotenv_file(bad_env)

        utf16_env = self.case_dir / "bad_utf16le.env"
        utf16_env.write_bytes("FOO=bar\n".encode("utf-16-le"))
        with self.assertRaises(ConfigError):
            parse_dotenv_file(utf16_env)

    def test_host_verifier_rejects_incomplete_inspect_and_invalid_world_invariants(self) -> None:
        real_cfg = load_config(WORKSPACE_ROOT)
        if real_cfg.godot_bin is None or not real_cfg.godot_bin.is_file():
            self.skipTest("GODOT_BIN not configured in .env.local")

        iso_mods = self.case_dir / "rogue_mods"
        rogue_dir = iso_mods / "rogue-mod"
        shutil.copytree(WORKSPACE_ROOT / "mods" / "_template", rogue_dir)
        pj = json.loads((rogue_dir / "plugin.json").read_text(encoding="utf-8"))
        pj["id"] = "rogue_mod"
        pj["name"] = "Rogue Mod"
        (rogue_dir / "plugin.json").write_text(json.dumps(pj, indent=2), encoding="utf-8")

        rogue_entry = """extends RefCounted

func inspect_import(path: String, _options: Dictionary, _host: RefCounted) -> Dictionary:
\treturn {
\t\t"ok": true,
\t\t"sha256": FileAccess.get_sha256(path),
\t\t"counts": {"unsupported": 0},
\t}

func prepare_import(_path: String, _options: Dictionary, _host: RefCounted) -> Dictionary:
\tvar fuid := "11111111111111111111111111111111"
\tvar luid := "22222222222222222222222222222222"
\tvar mods := {}
\tfor i: int in range(130):
\t\tmods["m_%d" % i] = {"version": 1, "state": {}}
\tmods["Invalid-Module-ID!"] = {"version": 0, "state": {}}
\treturn {
\t\t"ok": true,
\t\t"counts": {"records": 1, "unsupported": 0},
\t\t"world": {
\t\t\t"format": "fus.practice.world",
\t\t\t"version": 3,
\t\t\t"catalog": {
\t\t\t\t"active_floor_uid": fuid,
\t\t\t\t"floors": [{"id": 0, "floor_uid": fuid, "name": "1F", "color": Color.WHITE}],
\t\t\t\t"layers": {
\t\t\t\t\t"schema": "fus.floor_layers.v2",
\t\t\t\t\t"floors": [{"floor_uid": fuid, "default_layer_uid": luid, "layers": [{"layer_uid": luid, "name": "Entity", "kind": "entity", "locked": false}]}],
\t\t\t\t},
\t\t\t},
\t\t\t"entity_state": {
\t\t\t\t"version": 3,
\t\t\t\t"entities": [{
\t\t\t\t\t"id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
\t\t\t\t\t"entity_type": "object",
\t\t\t\t\t"entity_size": Vector2(1.0, 1.0),
\t\t\t\t\t"selectable_in_select_mode": "yes",
\t\t\t\t\t"footprint_radius": 32,
\t\t\t\t\t"fallback_color": "white",
\t\t\t\t\t"properties": {"z_index": 5},
\t\t\t\t\t"xform": {"pos": Vector2.ZERO, "rot": 0, "scale": Vector2.ONE, "extra": 1},
\t\t\t\t\t"components": [
\t\t\t\t\t\t{"script": "res://scenes/entities/components/comp_visual.gd", "state": {"visible": true, "modulate": Color.WHITE, "sprite_path": "", "fallback_color": Color.WHITE}},
\t\t\t\t\t\t{"script": "res://scenes/entities/components/comp_permission.gd", "state": {"owner_peer_id": ""}},
\t\t\t\t\t\t{"script": "res://modules/portal/comp_portal.gd", "state": {"pair_key": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}},
\t\t\t\t\t\t{"script": "res://modules/portal/comp_portal.gd", "state": {"pair_key": "cccccccccccccccccccccccccccccccc"}},
\t\t\t\t\t\t{"script": "bad_not_res_not_gd", "state": {}},
\t\t\t\t\t],
\t\t\t\t}],
\t\t\t},
\t\t\t"members": [],
\t\t\t"modules": {"version": 2, "entries": mods, "unexpected_key": 1},
\t\t},
\t}
"""
        (rogue_dir / "entry.gd").write_bytes(rogue_entry.encode("utf-8"))
        iso_cfg = WorkspaceConfig(
            workspace_root=WORKSPACE_ROOT.resolve(),
            mods_dir=iso_mods,
            sdk_dir=WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk",
            build_dir=(self.case_dir / "rogue_build").resolve(),
            cache_dir=(self.case_dir / "rogue_cache").resolve(),
            fuvtt_install_dir=real_cfg.fuvtt_install_dir,
            fus_repo_dir=real_cfg.fus_repo_dir,
            fus_source_ref=real_cfg.fus_source_ref,
            godot_bin=real_cfg.godot_bin,
        )
        res = verify_mod_with_host("rogue-mod", config=iso_cfg)
        self.assertFalse(res.ok)
        joined_fail = "\n".join(res.failures)
        self.assertIn("source_bytes", joined_fail)
        self.assertIn("assets", joined_fail)
        self.assertIn("entity[0].entity_size", joined_fail)
        self.assertIn("entity[0].selectable_in_select_mode", joined_fail)
        self.assertIn("entity[0].footprint_radius", joined_fail)
        self.assertIn("entity[0].fallback_color", joined_fail)
        self.assertIn("xform has exact keys", joined_fail)
        self.assertIn("xform.rot", joined_fail)
        self.assertIn("properties.z_index == 0", joined_fail)
        self.assertIn("components[4].script is res://", joined_fail)
        self.assertIn("world.members.size() == entities.size()", joined_fail)
        self.assertIn("unique component_id", joined_fail)
        self.assertIn("world.modules has exact keys", joined_fail)
        self.assertIn("world.modules.entries.size() <= 128", joined_fail)
        self.assertIn("valid module_id", joined_fail)
        self.assertIn(".version is int >= 1", joined_fail)

    def test_v1_semicolon_class_name_bypass_rejected_everywhere(self) -> None:
        """C4 / Bug 4: Catch `extends RefCounted; class_name Evil` across v1 validator, packager, archive, and host."""
        mod = scaffold_mod("v1-semi", config=self.cfg, import_extensions=["uvtt"])
        clean_entry = mod.entry_path.read_bytes()
        mod.entry_path.write_bytes(
            (
                "extends RefCounted; class_name EvilV1Global\n"
                "func inspect_import(_p: String, _o: Dictionary, _h: Object) -> Dictionary:\n"
                '\treturn {"ok": true}\n'
                "func prepare_import(_p: String, _o: Dictionary, _h: Object) -> Dictionary:\n"
                '\treturn {"ok": true}\n'
            ).encode("utf-8")
        )
        rep = validate_mod_dir(mod.target_dir, sdk_dir=self.cfg.sdk_dir)
        self.assertFalse(rep.ok)
        self.assertTrue(any("class_name" in e for e in rep.errors), msg=rep.errors)

        with self.assertRaises(PackageError):
            build_mod("v1-semi", config=self.cfg)

        bad_zip = self.case_dir / "v1_semi.zip"
        bad_zip.write_bytes(_make_mock_fobr_zip(entry_body="extends RefCounted; class_name EvilZipGlobal\n"))
        z_errs = validate_zip_archive(bad_zip)
        self.assertTrue(any("class_name" in e for e in z_errs), msg=z_errs)

        # Also test headless probe get_global_name() / semicolon catch via tampered built .zip if GODOT_BIN available
        real_cfg = load_config(WORKSPACE_ROOT)
        if real_cfg.godot_bin is not None and real_cfg.godot_bin.is_file():
            try:
                probe = subprocess.run(
                    [str(real_cfg.godot_bin), "--headless", "--quit", "--version"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError:
                probe = None
            if probe is not None and probe.returncode == 0:
                iso_cfg = WorkspaceConfig(
                    workspace_root=WORKSPACE_ROOT.resolve(),
                    mods_dir=self.cfg.mods_dir,
                    sdk_dir=WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk",
                    build_dir=self.cfg.build_dir,
                    cache_dir=self.cfg.cache_dir,
                    godot_bin=real_cfg.godot_bin,
                )
                mod.entry_path.write_bytes(clean_entry)
                art = build_mod("v1-semi", config=iso_cfg)
                with zipfile.ZipFile(art.zip_path, "r") as zin:
                    entries = [(info.filename, zin.read(info.filename)) for info in zin.infolist()]
                with zipfile.ZipFile(art.zip_path, "w") as zout:
                    for fname, data in entries:
                        if fname == "entry.gd":
                            data = (
                                b"extends RefCounted; class_name EvilHostGlobal\n"
                                b"func inspect_import(_p: String, _o: Dictionary, _h: Object) -> Dictionary:\n"
                                b'\treturn {"ok": true}\n'
                                b"func prepare_import(_p: String, _o: Dictionary, _h: Object) -> Dictionary:\n"
                                b'\treturn {"ok": true}\n'
                            )
                        zout.writestr(fname, data)
                future_ts = time.time() + 10
                os.utime(art.zip_path, (future_ts, future_ts))
                bm_path = self.cfg.build_dir / "v1-semi" / "build-manifest.json"
                bm = json.loads(bm_path.read_text(encoding="utf-8"))
                bm["sha256"] = hashlib.sha256(art.zip_path.read_bytes()).hexdigest()
                bm_path.write_text(json.dumps(bm, indent=2) + "\n", encoding="utf-8")
                os.utime(bm_path, (future_ts, future_ts))
                vres = verify_mod_with_host("v1-semi", config=iso_cfg)
                self.assertFalse(vres.ok)
                self.assertTrue(any("class_name" in f for f in vres.failures), msg=vres.failures)

    def test_write_synthetic_sample_strips_leading_dots(self) -> None:
        """Bug 10: Leading dot in import_extensions must not produce `synthetic_sample..uvtt`."""
        sample_path = _write_synthetic_sample(self.case_dir, {"id": "dot_ext", "import_extensions": [".uvtt"]})
        self.assertEqual(sample_path.name, "synthetic_sample.uvtt")
        self.assertTrue(sample_path.is_file())
        fallback_path = _write_synthetic_sample(self.case_dir, {"id": "empty_ext", "import_extensions": ["..."]})
        self.assertEqual(fallback_path.name, "synthetic_sample.fusdemo")

    def test_deployer_zip_file_dir_collision_and_http_adversarial_requests(self) -> None:
        """C6 / Bug 8: safe_extract_zip converts file/dir collisions to DeployError; HTTP server rejects traversal and POST."""
        # Case A: file 'sub' collides with directory 'sub/a.txt'
        buf_a = io.BytesIO()
        with zipfile.ZipFile(buf_a, "w") as zf:
            zf.writestr("sub", b"file-first")
            zf.writestr("sub/a.txt", b"nested-second")
        zip_a = self.case_dir / "coll_a.zip"
        zip_a.write_bytes(buf_a.getvalue())
        with self.assertRaises(DeployError):
            safe_extract_zip(zip_a, self.case_dir / "out_a")

        # Case B: directory 'sub/a.txt' created first, then file 'sub' tries to overwrite directory
        buf_b = io.BytesIO()
        with zipfile.ZipFile(buf_b, "w") as zf:
            zf.writestr("sub/a.txt", b"nested-first")
            zf.writestr("sub", b"file-over-dir")
        zip_b = self.case_dir / "coll_b.zip"
        zip_b.write_bytes(buf_b.getvalue())
        with self.assertRaises(DeployError):
            safe_extract_zip(zip_b, self.case_dir / "out_b")

        # HTTP server traversal `/%2e%2e/plugin.json` -> 404, non-GET (`POST`) -> 501
        pkg_zip = self.case_dir / "serve_mod" / "serve_mod.zip"
        pkg_zip.parent.mkdir(parents=True, exist_ok=True)
        pkg_zip.write_bytes(_make_mock_fobr_zip())
        srv_cfg = WorkspaceConfig(
            workspace_root=self.ws_root,
            mods_dir=self.cfg.mods_dir,
            sdk_dir=self.cfg.sdk_dir,
            build_dir=self.case_dir,
            cache_dir=self.cfg.cache_dir,
        )
        server = create_dev_http_server(config=srv_cfg, host="127.0.0.1", port=0)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            port = server.server_address[1]
            with self.assertRaises(HTTPError) as ctx_trav:
                urlopen(f"http://127.0.0.1:{port}/%2e%2e/plugin.json", timeout=5)
            self.assertEqual(ctx_trav.exception.code, 404)

            req_post = Request(f"http://127.0.0.1:{port}/serve_mod.zip", data=b"{}", method="POST")
            with self.assertRaises(HTTPError) as ctx_post:
                urlopen(req_post, timeout=5)
            self.assertEqual(ctx_post.exception.code, 501)
        finally:
            server.shutdown()
            server.server_close()
            t.join(timeout=5)

    def test_client_inspector_rejects_corrupt_and_truncated_embedded_pck(self) -> None:
        """C7: Fail loudly with PckFormatError on corrupt trailers, bad headers, out-of-bounds offsets, truncated entries, and ../ traversal."""
        # 1. File smaller than 52 bytes
        with self.assertRaises(PckFormatError):
            parse_embedded_pck_stream(io.BytesIO(b"tiny"))

        # 2. Bad trailer magic
        valid_exe = build_synthetic_embedded_pck_exe({"mods/ok.txt": b"hello"})
        bad_trailer = bytearray(valid_exe)
        bad_trailer[-4:] = b"BAD!"
        with self.assertRaises(PckFormatError):
            parse_embedded_pck_stream(io.BytesIO(bytes(bad_trailer)))

        # 3. Bad PCK header magic at embedded pck_start
        bad_hdr = bytearray(valid_exe)
        pck_size = struct.unpack("<Q", valid_exe[-12:-4])[0]
        pck_start = len(valid_exe) - 12 - pck_size
        bad_hdr[pck_start : pck_start + 4] = b"NOPE"
        with self.assertRaises(PckFormatError):
            parse_embedded_pck_stream(io.BytesIO(bytes(bad_hdr)))

        # 4. Out-of-bounds dir_offset in PCK v2 header (`dir_offset` is at pck_start + 32)
        bad_dir_off = bytearray(valid_exe)
        struct.pack_into("<Q", bad_dir_off, pck_start + 32, pck_size + 9999)
        with self.assertRaises(PckFormatError):
            parse_embedded_pck_stream(io.BytesIO(bytes(bad_dir_off)))

        # 5. Truncated entry table (huge entry count)
        trunc_entries = bytearray(valid_exe)
        dir_offset_rel = struct.unpack_from("<Q", valid_exe, pck_start + 32)[0]
        struct.pack_into("<I", trunc_entries, pck_start + dir_offset_rel, 50)
        with self.assertRaises(PckFormatError):
            parse_embedded_pck_stream(io.BytesIO(bytes(trunc_entries)))

        # 6. Path traversal inside PCK entry table during extract_embedded_pck
        trav_exe = build_synthetic_embedded_pck_exe({"../evil.txt": b"owned"})
        trav_path = self.case_dir / "trav.exe"
        trav_path.write_bytes(trav_exe)
        with self.assertRaises(PckFormatError):
            extract_embedded_pck(trav_path, self.case_dir / "pck_out")

        # 7. Out-of-bounds entry payload size in PCK entry table
        bad_entry_size = bytearray(valid_exe)
        name_len = struct.unpack_from("<I", valid_exe, pck_start + dir_offset_rel + 4)[0]
        size_pos = pck_start + dir_offset_rel + 8 + name_len + 8
        struct.pack_into("<Q", bad_entry_size, size_pos, 99999999)
        bad_entry_path = self.case_dir / "oob_entry.exe"
        bad_entry_path.write_bytes(bytes(bad_entry_size))
        with self.assertRaises(PckFormatError):
            parse_embedded_pck(bad_entry_path)

    def test_win32_wid_host_and_verify_host_ui_wid_flags(self) -> None:
        from fuvtt_devtools.win32_wid_host import (
            HiddenWin32WindowHost,
            build_wid_godot_args,
            is_win32_wid_supported,
        )

        args = build_wid_godot_args(123456, width=1440, height=820, quit_after=900)
        self.assertNotIn("--headless", args)
        self.assertIn("--wid", args)
        self.assertIn("123456", args)
        self.assertIn("--single-window", args)
        self.assertIn("gl_compatibility", args)
        self.assertIn("--quit-after", args)

        if is_win32_wid_supported():
            with HiddenWin32WindowHost(width=640, height=400) as wid_host:
                self.assertGreater(wid_host.hwnd, 0)
                tel = wid_host.snapshot_telemetry()
                self.assertFalse(tel.parent_visible)
                self.assertTrue(tel.focus_unchanged)
            self.assertEqual(wid_host.hwnd, 0)

        scaffold_mod("wid-ui-demo", config=self.cfg, mode="desktop-module")
        verify_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={"GODOT_BIN": str(self.fake_godot_bin)},
        )
        seen_cmds: list[list[str]] = []

        def _mock_wid_runner(cmd, *, cwd, env, timeout_seconds):
            seen_cmds.append(list(cmd))
            report_arg = [a for a in cmd if a.startswith("--report=")][0].split("=", 1)[1]
            shot_args = [a for a in cmd if a.startswith("--ui-screenshot=")]
            if shot_args:
                shot_path = Path(shot_args[0].split("=", 1)[1])
                shot_path.write_bytes(b"\x89PNG\r\n\x1a\nmock")
            Path(report_arg).write_text(
                json.dumps({"ok": True, "passed_checks": 30, "failures": [], "loaded_scripts": []}),
                encoding="utf-8",
            )
            return 0, "FUVTT_VERIFY_HOST PASS checks=30\n", "", False

        wid_res = verify_mod_with_host("wid-ui-demo", config=verify_cfg, runner=_mock_wid_runner, ui_wid=True)
        self.assertTrue(wid_res.ok, wid_res.failures)
        self.assertEqual(len(seen_cmds), 1)
        self.assertNotIn("--headless", seen_cmds[0])
        self.assertIn("--wid", seen_cmds[0])
        self.assertTrue(any(a.startswith("--ui-screenshot=") for a in seen_cmds[0]))
        self.assertIsNotNone(wid_res.ui_screenshot_path)


class M4LocalizationAndFupTests(BaseDevtoolsTestCase):
    def test_localization_validator_accepts_four_locales_and_plurals(self) -> None:
        res = scaffold_mod("loc-ok", config=self.cfg, import_extensions=["zip"])
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["localization"] = {
            "default_locale": "zh_CN",
            "messages": {
                "zh_CN": {
                    "plugin.name": "测试插件",
                    "item.count": {"one": "{count} 个", "other": "{count} 个"},
                },
                "en": {
                    "plugin.name": "Test Plugin",
                    "item.count": {"one": "{count} item", "other": "{count} items"},
                },
                "es": {
                    "plugin.name": "Complemento de prueba",
                    "item.count": {"one": "{count} elemento", "other": "{count} elementos"},
                },
                "zh_TW": {
                    "plugin.name": "測試外掛",
                    "item.count": {"one": "{count} 個", "other": "{count} 個"},
                },
            },
        }
        res.manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

        rep = validate_mod_dir(res.target_dir, mod_name="loc-ok", sdk_dir=self.cfg.sdk_dir)
        self.assertTrue(rep.ok, msg=str(rep.errors))

    def test_localization_validator_rejects_invalid_locales_keys_empty_and_values(self) -> None:
        res = scaffold_mod("loc-bad", config=self.cfg, import_extensions=["zip"])
        base_manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))

        bad_cases = [
            [],
            {},
            {"default_locale": "BAD_LOCALE_TOO_LONG_12345", "messages": {"en": {"plugin.name": "X"}}},
            {"default_locale": "zh_CN", "messages": {}},
            {"default_locale": "zh_CN", "messages": {"en": {}}},
            {"default_locale": "zh_CN", "messages": {"bad_locale!": {"plugin.name": "X"}}},
            {"default_locale": "zh_CN", "messages": {"zh_CN": {"plugin.name": "A"}, "zh-CN": {"plugin.name": "B"}}},
            {"default_locale": "zh_CN", "messages": {"en": {".leading_dot": "X"}}},
            {"default_locale": "zh_CN", "messages": {"en": {"plugin.name": ""}}},
            {"default_locale": "zh_CN", "messages": {"en": {"plugin.name": "x" * 8193}}},
            {"default_locale": "zh_CN", "messages": {"en": {"item.count": {"one": "1", "other": "n", "zero": "0"}}}},
        ]
        for bad_loc in bad_cases:
            manifest = dict(base_manifest)
            manifest["localization"] = bad_loc
            res.manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            rep = validate_mod_dir(res.target_dir, mod_name="loc-bad", sdk_dir=self.cfg.sdk_dir)
            self.assertFalse(rep.ok, msg=f"Expected rejection for localization={bad_loc!r}")
            self.assertTrue(
                any("invalid_plugin_localization" in err for err in rep.errors),
                msg=f"Missing invalid_plugin_localization for {bad_loc!r}: {rep.errors}",
            )

    def test_packager_emits_byte_identical_fup_and_supports_no_fup_flag(self) -> None:
        res = scaffold_mod("fup-demo", config=self.cfg, import_extensions=["zip"])
        art = build_mod("fup-demo", config=self.cfg)

        self.assertIsNotNone(art.fup_path)
        assert art.fup_path is not None
        self.assertTrue(art.zip_path.is_file())
        self.assertTrue(art.fup_path.is_file())
        self.assertEqual(art.fup_path.name, "fup-demo.fup")
        self.assertEqual(compute_file_sha256(art.fup_path), art.sha256)
        self.assertEqual(compute_file_sha256(art.zip_path), art.sha256)
        self.assertEqual(art.zip_path.read_bytes(), art.fup_path.read_bytes())
        self.assertEqual(validate_zip_archive(art.fup_path), [])

        bm = json.loads(art.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(bm.get("fup_filename"), "fup-demo.fup")
        self.assertEqual(bm.get("zip_filename"), "fup-demo.zip")
        self.assertEqual(bm.get("sha256"), art.sha256)

        # CLI --no-fup suppresses .fup and removes stale .fup
        rc_no_fup = fuvtt_cli.main(["build", "fup-demo", "--no-fup"], config=self.cfg)
        self.assertEqual(rc_no_fup, 0)
        self.assertTrue(art.zip_path.is_file())
        self.assertFalse(art.fup_path.exists())
        bm_no_fup = json.loads(art.manifest_path.read_text(encoding="utf-8"))
        self.assertIsNone(bm_no_fup.get("fup_filename"))

        # CLI --emit-fup re-emits .fup
        rc_emit = fuvtt_cli.main(["build", "fup-demo", "--emit-fup"], config=self.cfg)
        self.assertEqual(rc_emit, 0)
        self.assertTrue(art.fup_path.is_file())
        self.assertEqual(compute_file_sha256(art.fup_path), compute_file_sha256(art.zip_path))


class SyncUpstreamTests(BaseDevtoolsTestCase):
    def _setup_mock_fus_repos_and_archive(self) -> tuple[WorkspaceConfig, Path, Path, Path, str]:
        fake_fus_dev = self.case_dir / "FakeFusDev"
        self.fake_fus_repo.mkdir(parents=True, exist_ok=True)
        fake_fus_dev.mkdir(parents=True, exist_ok=True)

        # Initialize fake_fus_dev as a real git repo on branch `ansur-dev`
        subprocess.run(["git", "-C", str(fake_fus_dev), "init", "-q", "-b", "ansur-dev"], check=True)
        subprocess.run(["git", "-C", str(fake_fus_dev), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(fake_fus_dev), "config", "user.name", "TestBot"], check=True)
        subprocess.run(["git", "-C", str(fake_fus_dev), "config", "core.autocrlf", "false"], check=True)

        (fake_fus_dev / "project.godot").write_bytes(b'[application]\nconfig/name="FuVTT"\nconfig/version="0.0.92"\n')
        (fake_fus_dev / "scenes" / "app").mkdir(parents=True, exist_ok=True)
        (fake_fus_dev / "scenes" / "app" / "export_identity.gd").write_bytes(
            (
                "extends Node\n"
                "func _check_bundled(session_plugins: Node) -> bool:\n"
                "\treturn session_plugins.rows.any(func(r: Dictionary) -> bool: "
                'return str(r.get("id", "")) == "fvtt_world_importer" and bool(r.get("enabled", false)) '
                'and str((r.get("manifest", {}) as Dictionary).get("version", "")) == "0.3.3")\n'
            ).encode("utf-8")
        )
        (fake_fus_dev / "tests").mkdir(parents=True, exist_ok=True)
        (fake_fus_dev / "tests" / "check_v070_fvtt_and_doors.gd").write_bytes(
            (
                "extends SceneTree\n"
                "func _build_downgraded(txt: String, ver: String) -> String:\n"
                "\treturn txt.replace('\"version\": \"0.3.3\"', '\"version\": \"' + ver + '\"')\n"
                "# 1. Bundled FVTT v0.3.3 seeding\n"
                'var fvtt_ver := "0.3.3"\n'
                'var msg1 := "Steam 模式自动内置 fvtt_world_importer 0.3.3"\n'
                'var msg2 := upg_ver == "0.3.3"\n'
                'var msg3 := "升级至 0.3.3 并保留设置"\n'
                "# 2. Import synthetic FVTT world via installed 0.3.3 plugin\n"
                'var msg4 := "FVTT 0.3.3 成功导入测试世界"\n'
            ).encode("utf-8")
        )
        (fake_fus_dev / "tools").mkdir(parents=True, exist_ok=True)
        (fake_fus_dev / "tools" / "update-ui-translations.py").write_bytes(
            (
                "import sys\n"
                "if '--audit' in sys.argv:\n"
                "    print('Unreviewed Chinese literals: 0')\n"
                "else:\n"
                "    print('Reviewed UI: 10; errors: 0')\n"
                "sys.exit(0)\n"
            ).encode("utf-8")
        )
        pkg_dir = fake_fus_dev / "plugin_packages" / "fvtt_world_importer"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "plugin.json").write_bytes(b'{"id": "fvtt_world_importer", "version": "0.3.3"}\n')
        (pkg_dir / "stale_old.gd").write_bytes(b"extends RefCounted\n")
        (fake_fus_dev / "plugin_packages" / "fvtt-world-importer.zip").write_bytes(b"old-zip")

        subprocess.run(["git", "-C", str(fake_fus_dev), "add", "."], check=True)
        subprocess.run(["git", "-C", str(fake_fus_dev), "commit", "-q", "-m", "init ansur-dev"], check=True)

        # Build mock fvtt-world-importer v0.4.0 and archive it
        res = scaffold_mod("fvtt-world-importer", config=self.cfg, import_extensions=["zip", "7z"])
        manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
        manifest["version"] = "0.4.0"
        res.manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        art = build_mod("fvtt-world-importer", config=self.cfg)
        assert art.fup_path is not None

        archive_dir = self.cfg.build_dir / "archive" / "fvtt-world-importer-v0.4.0"
        archive_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(art.zip_path, archive_dir / "fvtt-world-importer.zip")
        shutil.copyfile(art.fup_path, archive_dir / "fvtt-world-importer.fup")
        shutil.copyfile(art.manifest_path, archive_dir / "build-manifest.json")

        sync_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={
                "FUS_REPO_DIR": str(self.fake_fus_repo),
                "FUS_DEV_DIR": str(fake_fus_dev),
            },
        )
        return sync_cfg, self.fake_fus_repo, fake_fus_dev, archive_dir, art.sha256

    def test_sync_upstream_guards_reject_path_overlap_live_build_dirty_sha_crlf_and_literal(self) -> None:
        sync_cfg, fake_repo, fake_dev, archive_dir, sha = self._setup_mock_fus_repos_and_archive()

        # 1. Path isolation guard (FUS_DEV_DIR == FUS_REPO_DIR)
        same_cfg = load_config(
            self.ws_root,
            env_file=self.env_file,
            environ={"FUS_REPO_DIR": str(fake_dev), "FUS_DEV_DIR": str(fake_dev)},
        )
        with self.assertRaises(SyncUpstreamError):
            run_upstream_sync(
                expected_sha256=sha,
                source=archive_dir,
                config=same_cfg,
            )

        # 2. Live build/<mod> directory refused by default
        with self.assertRaises(SyncUpstreamError):
            run_upstream_sync(
                expected_sha256=sha,
                source=sync_cfg.build_dir / "fvtt-world-importer",
                config=sync_cfg,
            )

        # 3. Dirty worktree guard
        dirty_file = fake_dev / "dirty_note.txt"
        dirty_file.write_bytes(b"uncommitted\n")
        with self.assertRaises(SyncUpstreamError):
            run_upstream_sync(
                expected_sha256=sha,
                source=archive_dir,
                config=sync_cfg,
            )
        dirty_file.unlink()

        # 4. SHA-256 mismatch rejection
        with self.assertRaises(SyncUpstreamError):
            run_upstream_sync(
                expected_sha256="0" * 64,
                source=archive_dir,
                config=sync_cfg,
            )

        bad_fup_dir = self.case_dir / "bad_fup_archive"
        shutil.copytree(archive_dir, bad_fup_dir)
        (bad_fup_dir / "fvtt-world-importer.fup").write_bytes(b"tampered")
        with self.assertRaises(SyncUpstreamError):
            run_upstream_sync(
                expected_sha256=sha,
                source=bad_fup_dir,
                config=sync_cfg,
            )

        # 5. CRLF rejection inside zip text entries
        crlf_dir = self.case_dir / "crlf_archive"
        shutil.copytree(archive_dir, crlf_dir)
        crlf_zip = crlf_dir / "fvtt-world-importer.zip"
        with zipfile.ZipFile(crlf_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("plugin.json", '{"id": "fvtt_world_importer", "version": "0.4.0"}\n')
            zf.writestr("entry.gd", "extends RefCounted\r\n")
        shutil.copyfile(crlf_zip, crlf_dir / "fvtt-world-importer.fup")
        crlf_sha = compute_file_sha256(crlf_zip)
        bm = json.loads((crlf_dir / "build-manifest.json").read_text(encoding="utf-8"))
        bm["sha256"] = crlf_sha
        (crlf_dir / "build-manifest.json").write_text(json.dumps(bm), encoding="utf-8")
        with self.assertRaises(SyncUpstreamError) as cm_crlf:
            run_upstream_sync(expected_sha256=crlf_sha, source=crlf_dir, config=sync_cfg)
        self.assertIn("CRLF", str(cm_crlf.exception))

        # 6. Version literal guard (no space after colon in `"version":"0.4.0"`)
        lit_dir = self.case_dir / "lit_archive"
        shutil.copytree(archive_dir, lit_dir)
        lit_zip = lit_dir / "fvtt-world-importer.zip"
        with zipfile.ZipFile(lit_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("plugin.json", '{"id":"fvtt_world_importer","version":"0.4.0"}\n')
            zf.writestr("entry.gd", "extends RefCounted\n")
        shutil.copyfile(lit_zip, lit_dir / "fvtt-world-importer.fup")
        lit_sha = compute_file_sha256(lit_zip)
        bm_lit = json.loads((lit_dir / "build-manifest.json").read_text(encoding="utf-8"))
        bm_lit["sha256"] = lit_sha
        (lit_dir / "build-manifest.json").write_text(json.dumps(bm_lit), encoding="utf-8")
        with self.assertRaises(SyncUpstreamError) as cm_lit:
            run_upstream_sync(expected_sha256=lit_sha, source=lit_dir, config=sync_cfg)
        self.assertIn('"version": "0.4.0"', str(cm_lit.exception))
        self.assertEqual(list(fake_repo.iterdir()), [])

    def test_sync_upstream_precheck_and_s1_sync_cli_roundtrip(self) -> None:
        sync_cfg, _fake_repo, fake_dev, archive_dir, sha = self._setup_mock_fus_repos_and_archive()
        precheck_seen: list[tuple[str, str]] = []

        def _mock_precheck_runner(dev_dir: Path, _cfg: WorkspaceConfig, _godot_bin: Path | str | None, ver: str) -> None:
            branch = subprocess.check_output(
                ["git", "-C", str(dev_dir), "rev-parse", "--abbrev-ref", "HEAD"],
                text=True,
            ).strip()
            precheck_seen.append((branch, ver))
            self.assertEqual(branch, f"precheck/fvtt-{ver}")
            self.assertEqual(compute_file_sha256(dev_dir / "plugin_packages" / "fvtt-world-importer.zip"), sha)
            self.assertFalse((dev_dir / "plugin_packages" / "fvtt_world_importer" / "stale_old.gd").exists())

        receipt_pc = run_upstream_sync(
            expected_sha256=sha,
            source=archive_dir,
            precheck=True,
            config=sync_cfg,
            precheck_test_runner=_mock_precheck_runner,
        )
        self.assertEqual(receipt_pc.mode, "precheck")
        self.assertTrue(receipt_pc.precheck_cleaned)
        self.assertEqual(precheck_seen, [("precheck/fvtt-0.4.0", "0.4.0")])

        # After precheck, ansur-dev must be restored and completely clean with original 0.3.3 files
        post_branch = subprocess.check_output(
            ["git", "-C", str(fake_dev), "rev-parse", "--abbrev-ref", "HEAD"],
            text=True,
        ).strip()
        self.assertEqual(post_branch, "ansur-dev")
        self.assertEqual(
            subprocess.check_output(["git", "-C", str(fake_dev), "status", "--porcelain"], text=True).strip(),
            "",
        )
        branches = subprocess.check_output(["git", "-C", str(fake_dev), "branch"], text=True)
        self.assertNotIn("precheck/fvtt-0.4.0", branches)
        self.assertTrue((fake_dev / "plugin_packages" / "fvtt_world_importer" / "stale_old.gd").is_file())
        self.assertIn('"0.3.3"', (fake_dev / "scenes" / "app" / "export_identity.gd").read_text(encoding="utf-8"))

        # Now run S1 sync via fuvtt_cli.py `sync-upstream`
        rc = fuvtt_cli.main(
            [
                "sync-upstream",
                "--mod",
                "fvtt-world-importer",
                "--expected-version",
                "0.4.0",
                "--expected-sha256",
                sha,
                "--source",
                str(archive_dir),
            ],
            config=sync_cfg,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(compute_file_sha256(fake_dev / "plugin_packages" / "fvtt-world-importer.zip"), sha)
        self.assertFalse((fake_dev / "plugin_packages" / "fvtt_world_importer" / "stale_old.gd").exists())
        exp_id_text = (fake_dev / "scenes" / "app" / "export_identity.gd").read_text(encoding="utf-8")
        self.assertNotIn("0.3.3", exp_id_text)
        self.assertIn('"0.4.0"', exp_id_text)
        v070_text = (fake_dev / "tests" / "check_v070_fvtt_and_doors.gd").read_text(encoding="utf-8")
        self.assertNotIn("0.3.3", v070_text)
        self.assertEqual(v070_text.count("0.4.0"), 8)

        # Verify Git index parity directly
        idx_zip = subprocess.check_output(
            ["git", "-C", str(fake_dev), "show", ":plugin_packages/fvtt-world-importer.zip"]
        )
        self.assertEqual(hashlib.sha256(idx_zip).hexdigest(), sha)

        # Idempotent re-run after committing S1
        subprocess.run(["git", "-C", str(fake_dev), "commit", "-q", "-m", "chore(plugins): sync 0.4.0"], check=True)
        receipt_idem = run_upstream_sync(
            expected_sha256=sha,
            source=archive_dir,
            config=sync_cfg,
        )
        self.assertEqual(receipt_idem.export_identity_replacements, 1)
        self.assertEqual(receipt_idem.v070_test_replacements, 8)
        self.assertEqual(receipt_idem.changed_files, [])


if __name__ == "__main__":
    unittest.main()
