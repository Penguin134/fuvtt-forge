"""Tier 0: R1/R2/R3 Harness, Devtools Isolation, `.7z` Tooling, and Fixture Smoke Tests."""

from __future__ import annotations

import json
from pathlib import Path
import unittest
import zipfile

from e2e_fvtt_importer.harness import (
    BatchExecutionSummary,
    ProbeCaseSpec,
    ProbeSession,
    WORKSPACE_ROOT,
)
from fuvtt_devtools.packager import build_mod
from fuvtt_devtools.validator import validate_mod_dir, validate_zip_archive

from . import DEFAULT_OPTIONS
from .assertions import (
    assert_case_clean,
    assert_valid_inspect_ok,
    assert_valid_practice_world_v3,
)
from .fixtures import (
    build_iso_workspace_config,
    create_isolated_probe_session,
    decode_leveldb_collection,
    is_tar_available,
    make_dnd_v14_character,
    make_dnd_v14_npc,
    make_module_json,
    make_pf2e_actor,
    make_pf2e_scene,
    make_png_bytes,
    make_v13_token_override,
    make_v14_world_json,
    make_v9_scene,
    make_v9_token_override,
    make_v9_world_json,
    make_webp_bytes,
    build_v14_world,
    write_adventure_module,
)


class Tier0R1R2SmokeTests(unittest.TestCase):
    """Smoke checks for isolated devtools, Godot IPC, tar `.7z` CLI, R1/R2 fixtures, and `module_registry.gd`."""

    session: ProbeSession
    batch: BatchExecutionSummary
    sample_world_json: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = create_isolated_probe_session("r1r2_t0")
        cls.session.setup(require_godot=True)
        assert cls.session.fixture_dir is not None

        wdir = cls.session.fixture_dir / "t0_smoke_v14"
        cls.sample_world_json = build_v14_world(
            wdir,
            world_json=make_v14_world_json(world_id="r1r2_t0", title="R1R2 Smoke"),
            scenes=[make_v9_scene("s1", "Smoke Hall", width=1500, height=1200)],
            actors=[],
        )
        cls.batch = cls.session.run_batch(
            [
                ProbeCaseSpec(
                    case_id="t0_baseline",
                    sample_path=cls.sample_world_json.as_posix(),
                    options=dict(DEFAULT_OPTIONS),
                )
            ],
            timeout_seconds=60,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.session.cleanup()

    def test_t0_01_isolated_validate_and_build_mod(self) -> None:
        assert self.session.run_dir is not None
        iso_cfg = build_iso_workspace_config(self.session.run_dir / "t0_iso", base_cfg=self.session.cfg)
        report = validate_mod_dir(iso_cfg.mods_dir / "fvtt-world-importer", mod_name="fvtt-world-importer", sdk_dir=iso_cfg.sdk_dir)
        self.assertTrue(report.ok, f"validate_mod_dir failed: {report.errors}")
        artifact = build_mod("fvtt-world-importer", config=iso_cfg, bump_dev=False)
        self.assertTrue(artifact.zip_path.is_file())
        self.assertEqual(validate_zip_archive(artifact.zip_path), [])
        with zipfile.ZipFile(artifact.zip_path, "r") as zf:
            names = set(zf.namelist())
        self.assertIn("plugin.json", names)
        self.assertIn("entry.gd", names)

    def test_t0_02_godot_probe_compile_and_baseline_ipc(self) -> None:
        self.assertEqual(self.batch.compile_failures, [])
        self.assertTrue(self.batch.entry_valid)
        self.assertEqual(self.batch.global_log_errors, [])
        res = self.batch.results["t0_baseline"]
        assert_case_clean(self, res)
        assert_valid_inspect_ok(self, res, self.sample_world_json)
        assert_valid_practice_world_v3(self, res)

    def test_t0_03_tar_7z_cli_availability(self) -> None:
        self.assertTrue(is_tar_available(), "System `tar` (`bsdtar`) is required for safe .7z extraction")

    def test_t0_04_r1_r2_fixture_builders_self_check(self) -> None:
        assert self.session.fixture_dir is not None
        png = make_png_bytes(2, 2)
        webp = make_webp_bytes()
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertEqual(webp[:4], b"RIFF")

        pc = make_dnd_v14_character("pc1", "Valen")
        npc = make_dnd_v14_npc("npc1", "Bugbear")
        v9_tok = make_v9_token_override("t1", "Bugbear", actor_id="npc1", hp_override={"value": 12})
        v13_tok = make_v13_token_override("t2", "Valen", actor_id="pc1", hp_override={"value": 20})
        self.assertEqual(pc["type"], "character")
        self.assertEqual(npc["type"], "npc")
        self.assertEqual(v9_tok["actorData"]["data"]["attributes"]["hp"]["value"], 12)
        self.assertEqual(v13_tok["delta"]["system"]["attributes"]["hp"]["value"], 20)

        pf_pc = make_pf2e_actor("p1", "Ezren", actor_type="character", hp_value=24, hp_max=24, ac_value=17)
        pf_loot = make_pf2e_actor("l1", "Chest", actor_type="loot")
        self.assertIsNone(pf_loot["system"]["attributes"]["hp"])
        self.assertEqual(pf_pc["system"]["attributes"]["hp"]["max"], 24)

        mod_dir = self.session.fixture_dir / "t0_adv_selfcheck"
        mj = write_adventure_module(
            mod_dir,
            module_json=make_module_json(module_id="t0-adv"),
            adventure_id="adv01",
            scenes=[make_pf2e_scene("sc1", "Stage")],
            actors=[pf_pc, pf_loot],
            assets={"assets/bg.png": png},
        )
        self.assertTrue(mj.is_file())
        decoded = decode_leveldb_collection(mod_dir / "packs" / "adventures")
        self.assertIn(b"!adventures!adv01", decoded)
        adv = json.loads(decoded[b"!adventures!adv01"].decode("utf-8"))
        self.assertEqual(len(adv["scenes"]), 1)
        self.assertEqual(len(adv["actors"]), 2)

    def test_t0_05_module_registry_catalog_entries_present(self) -> None:
        sdk_dir = WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk"
        gd_files = list(sdk_dir.rglob("*.gd"))
        self.assertEqual(len(gd_files), 35, f"Expected 35 fu_sdk .gd files, got {len(gd_files)}")
        reg_text = (sdk_dir / "plugins" / "module_registry.gd").read_text(encoding="utf-8")
        for mod_id in (
            "entity_box",
            "avg",
            "dnd_character_sheet",
            "monster_compendium",
            "stat_bubbles",
        ):
            self.assertIn(f'"{mod_id}"', reg_text, f"module_registry.gd missing FUS v0.0.65 module {mod_id!r}")
