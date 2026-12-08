"""Tier 4: Real-World Application Scenarios (W1, W2, W3, W4a, W4b, W5)."""

from __future__ import annotations

import os
from pathlib import Path
import unittest

from e2e_fvtt_importer.assertions import (
    assert_actor_preserved,
    get_component,
    get_entities,
    get_floor_by_name,
    get_floors,
    get_obstacle_entities,
    get_unit_entities,
)
from e2e_fvtt_importer.harness import (
    BatchExecutionSummary,
    ProbeCaseSpec,
    ProbeSession,
)
from fuvtt_devtools.host_verifier import verify_mod_with_host
from fuvtt_devtools.packager import build_mod
from fuvtt_devtools.validator import validate_mod_dir, validate_zip_archive

from . import DEFAULT_OPTIONS
from .assertions import (
    assert_module_enable_guidance_warning,
    assert_no_stat_bubble_comp,
    assert_pc_statblock_mutual_exclusion,
    assert_pf2e_system_isolation,
    assert_valid_dnd_character_sheet_module,
    assert_valid_inspect_ok,
    assert_valid_monster_statblock_comp,
    assert_valid_practice_world_v3,
    assert_valid_stat_bubble_comp,
    assert_world_byte_budgets,
    find_dnd_card_by_name,
    find_units_by_name,
)
from .fixtures import (
    build_iso_workspace_config,
    build_v14_world,
    create_isolated_probe_session,
    extract_7z_to_dir,
    is_tar_available,
    make_armor_item,
    make_dnd_class_item,
    make_dnd_feat_item,
    make_dnd_spell_item,
    make_dnd_v14_character,
    make_dnd_v14_npc,
    make_dnd_weapon_item,
    make_light,
    make_module_json,
    make_pf2e_actor,
    make_pf2e_scene,
    make_png_bytes,
    make_v13_token_override,
    make_v14_world_json,
    make_v9_scene,
    make_wall,
    make_webp_bytes,
    pack_world_zip,
    redact_r1_r2_path,
    resolve_bgdia_zip_path_r1_r2,
    resolve_pf2e_7z_path,
    write_adventure_module,
)


class Tier4R1R2WorkloadTests(unittest.TestCase):
    """Tier 4 real-world & end-to-end workloads covering R1, R2, and R3."""

    session: ProbeSession
    batch_synth: BatchExecutionSummary
    batch_real: BatchExecutionSummary
    sample_paths: dict[str, Path]
    pf2e_7z_path: Path | None
    bgdia_zip_path: Path | None
    pf2e_unpacked_manifest: Path | None = None
    pf2e_repacked_zip: Path | None = None
    pf2e_extract_error: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = create_isolated_probe_session("r1r2_t4")
        cls.session.setup(require_godot=True)
        assert cls.session.fixture_dir is not None
        fdir = cls.session.fixture_dir
        cls.sample_paths = {}

        cls.pf2e_7z_path = resolve_pf2e_7z_path()
        cls.bgdia_zip_path = resolve_bgdia_zip_path_r1_r2()

        png = make_png_bytes(8, 8, (80, 150, 220, 255))
        webp = make_webp_bytes((150, 100, 60, 255))

        # --- W3: Synthetic PF2e PC + NPC + Hazard + Loot + delta workload ---
        w3_dir = fdir / "t4_w3_pf2e"
        write_adventure_module(
            w3_dir,
            module_json=make_module_json(module_id="w3-pf2e-stage", system="pf2e"),
            adventure_id="adv_w3",
            scenes=[
                make_pf2e_scene(
                    "sc_w3",
                    "Grand Stage",
                    background_src="modules/w3-pf2e-stage/assets/stage.webp",
                    walls=[
                        make_wall("w1", [100, 100, 1000, 100], sight=30, light=30),
                        make_wall("d1", [1000, 100, 1000, 600], sight=30, light=30, door=1, ds=0),
                    ],
                    lights=[make_light("lt1", 500, 300, bright=30, dim=60)],
                    tokens=[
                        make_v13_token_override("tk_pc", "Valeros", actor_id="w3_pc", img="modules/w3-pf2e-stage/assets/pc.webp", x=250, y=300, actor_link=True, disposition=1),
                        make_v13_token_override("tk_npc", "Stage Rogue", actor_id="w3_npc", img="modules/w3-pf2e-stage/assets/npc.webp", x=450, y=300),
                        make_v13_token_override("tk_npc_d", "Bruised Rogue", actor_id="w3_npc", img="modules/w3-pf2e-stage/assets/npc.webp", x=600, y=300, hp_override={"value": 19, "temp": 4}, ac_override={"value": 21}),
                        make_v13_token_override("tk_haz", "Mocking Puppets", actor_id="w3_haz", x=750, y=300, disposition=0),
                        make_v13_token_override("tk_haz0", "Thunderclap Rune", actor_id="w3_haz0", x=850, y=300, disposition=0),
                        make_v13_token_override("tk_loot", "Props Chest", actor_id="w3_loot", x=950, y=300, disposition=0),
                    ],
                )
            ],
            actors=[
                make_pf2e_actor("w3_pc", "Valeros", actor_type="character", hp_value=42, hp_max=48, hp_temp=5, ac_value=21, level=4),
                make_pf2e_actor("w3_npc", "Stage Rogue", actor_type="npc", hp_value=85, hp_max=85, ac_value=24, level=5),
                make_pf2e_actor("w3_haz", "Mocking Puppets", actor_type="hazard", hp_value=70, hp_max=70, ac_value=30, level=8),
                make_pf2e_actor("w3_haz0", "Thunderclap Rune", actor_type="hazard", hp_value=0, hp_max=0, ac_value=0, level=5),
                make_pf2e_actor("w3_loot", "Props Chest", actor_type="loot"),
            ],
            assets={"assets/stage.webp": webp, "assets/pc.webp": webp, "assets/npc.webp": webp},
        )
        w3_zip = pack_world_zip(w3_dir, fdir / "t4_w3_pf2e.zip", depth=1, root_name="w3-pf2e-stage")
        cls.sample_paths["t4_w3"] = w3_zip

        # --- W4b: Full D&D PC Sheet + Monster Statblock + Stat Bubble Workload ---
        w4b_pcs = [
            make_dnd_v14_character(
                "pc_elrond",
                "Elrond",
                img="worlds/w4b_dnd/pc1.png",
                level=7,
                hp_value=55,
                hp_max=60,
                hp_temp=5,
                ac_flat=19,
                proficient_saves=("str", "con"),
                proficient_skills={"ath": 1, "prc": 2},
                items=[
                    make_dnd_class_item("c1", "Fighter", levels=7, hit_dice="d10"),
                    make_dnd_weapon_item("w1", "Longsword"),
                    make_armor_item("a1", "Half Plate", armor_value=15, v14=True),
                    make_dnd_feat_item("f1", "Second Wind"),
                ],
            ),
            make_dnd_v14_character(
                "pc_lyra",
                "Lyra",
                img="worlds/w4b_dnd/pc2.png",
                level=6,
                hp_value=39,
                hp_max=42,
                ac_flat=16,
                proficient_saves=("dex", "int"),
                proficient_skills={"ste": 2, "arc": 1},
                items=[
                    make_dnd_class_item("c2", "Wizard", levels=6, hit_dice="d6", spellcasting_ability="int"),
                    make_dnd_spell_item("s2", "Fireball", level=3),
                ],
            ),
            make_dnd_v14_character("pc_unp", "Garrick", level=3, hp_value=24, hp_max=24, ac_flat=15),
        ]
        w4b_npcs = [
            make_dnd_v14_npc("npc_gob", "Goblin Boss", img="worlds/w4b_dnd/gob.png", cr=1.0, size="sm", hp_value=21, hp_max=21, ac_flat=17),
            make_dnd_v14_npc("npc_oni", "Oni", img="worlds/w4b_dnd/oni.png", cr=7.0, size="lg", hp_value=110, hp_max=110, ac_flat=16),
        ]
        w4b_path = build_v14_world(
            fdir / "w4b_dnd",
            world_json=make_v14_world_json(world_id="w4b_dnd", title="W4b Full D&D"),
            scenes=[
                make_v9_scene(
                    "sc_1",
                    "Keep Gate",
                    img="worlds/w4b_dnd/bg.png",
                    walls=[make_wall("wd1", [100, 100, 900, 100], door=1, ds=0)],
                    lights=[make_light("lt1", 300, 300)],
                    tokens=[
                        make_v13_token_override("tk_el", "Elrond", actor_id="pc_elrond", img="worlds/w4b_dnd/pc1.png", x=200, y=300, actor_link=True, disposition=1),
                        make_v13_token_override("tk_ly", "Lyra", actor_id="pc_lyra", img="worlds/w4b_dnd/pc2.png", x=300, y=300, actor_link=True, disposition=1),
                        make_v13_token_override("tk_gb", "Goblin Boss", actor_id="npc_gob", img="worlds/w4b_dnd/gob.png", x=600, y=300),
                        make_v13_token_override("tk_on", "Wounded Oni", actor_id="npc_oni", img="worlds/w4b_dnd/oni.png", x=800, y=300, hp_override={"value": 47, "temp": 10}, ac_override={"flat": 18, "calc": "flat"}),
                    ],
                )
            ],
            actors=w4b_pcs + w4b_npcs,
            assets={"bg.png": png, "pc1.png": png, "pc2.png": png, "gob.png": png, "oni.png": png},
        )
        cls.sample_paths["t4_w4b"] = w4b_path

        cls.batch_synth = cls.session.run_batch(
            [
                ProbeCaseSpec("t4_w3", w3_zip.as_posix(), dict(DEFAULT_OPTIONS)),
                ProbeCaseSpec("t4_w4b", w4b_path.as_posix(), dict(DEFAULT_OPTIONS)),
            ],
            timeout_seconds=180,
        )

        # --- Real-world batches (W1, W2, W4a) ---
        real_cases: list[ProbeCaseSpec] = []
        if cls.pf2e_7z_path is not None and cls.pf2e_7z_path.is_file() and is_tar_available():
            try:
                manifest = extract_7z_to_dir(cls.pf2e_7z_path, fdir / "pf2e_ap204_unpacked", timeout_seconds=120)
                cls.pf2e_unpacked_manifest = manifest
                cls.sample_paths["t4_w1"] = manifest
                real_cases.append(ProbeCaseSpec("t4_w1", manifest.as_posix(), dict(DEFAULT_OPTIONS), skip_deep_diff=True))

                repacked = pack_world_zip(
                    manifest.parent,
                    fdir / "pf2e_ap204_repacked.zip",
                    depth=1,
                    root_name=manifest.parent.name,
                )
                cls.pf2e_repacked_zip = repacked
                cls.sample_paths["t4_w2"] = repacked
                real_cases.append(ProbeCaseSpec("t4_w2", repacked.as_posix(), dict(DEFAULT_OPTIONS), skip_deep_diff=True))
            except Exception as exc:  # noqa: BLE001
                cls.pf2e_extract_error = str(exc)

        if cls.bgdia_zip_path is not None and cls.bgdia_zip_path.is_file():
            cls.sample_paths["t4_w4a"] = cls.bgdia_zip_path
            real_cases.append(ProbeCaseSpec("t4_w4a", cls.bgdia_zip_path.as_posix(), dict(DEFAULT_OPTIONS), skip_deep_diff=True))

        if real_cases:
            cls.batch_real = cls.session.run_batch(real_cases, timeout_seconds=300)
        else:
            cls.batch_real = BatchExecutionSummary([], [], True, [], {})

    @classmethod
    def tearDownClass(cls) -> None:
        cls.session.cleanup()

    def _require_external(self, present: bool, label: str, env_var: str) -> None:
        if not present:
            safe = redact_r1_r2_path(label, pf2e_7z_path=self.pf2e_7z_path, bgdia_zip_path=self.bgdia_zip_path)
            if os.environ.get("FUVTT_E2E_REQUIRE_FIXTURES") == "1":
                self.fail(f"Required external fixture {safe} missing while FUVTT_E2E_REQUIRE_FIXTURES=1; set {env_var}")
            self.skipTest(f"External fixture {safe} unavailable in current environment (set {env_var})")

    def test_t4_w1_real_pf2e_ap204_unpacked_module_json(self) -> None:
        if self.pf2e_extract_error is not None:
            self.fail(f"PF2e .7z extraction failed: {self.pf2e_extract_error}")
        self._require_external(
            self.pf2e_unpacked_manifest is not None and "t4_w1" in self.batch_real.results,
            "<FUVTT_PF2E_7Z>",
            "FUVTT_PF2E_7Z",
        )
        assert self.pf2e_unpacked_manifest is not None
        res = self.batch_real.results["t4_w1"]
        ins = assert_valid_inspect_ok(self, res, self.pf2e_unpacked_manifest)
        self.assertEqual(ins["counts"]["maps"], 31)
        self.assertGreaterEqual(int(ins["unique_images"]), 195)

        world = assert_valid_practice_world_v3(self, res)
        assert res.prepare_result is not None
        self.assertEqual(int(res.prepare_result["counts"]["assets"]), 115)
        imp_actors = world.get("modules", {}).get("entries", {}).get("fvtt_world_importer", {}).get("state", {}).get("actors", [])
        archived_sprites = {str(a.get("sprite_ref", "")) for a in imp_actors if isinstance(a, dict) and a.get("sprite_ref")}
        entity_sprites = {
            str(e["components"][0]["state"].get("sprite_path", ""))
            for e in get_entities(world)
            if e.get("components") and str(e["components"][0].get("state", {}).get("sprite_path", ""))
        }
        self.assertGreaterEqual(len(archived_sprites | entity_sprites), 136)
        assert_world_byte_budgets(self, res, probe_mode=True)
        assert_pf2e_system_isolation(self, world)

        self.assertEqual(len(get_floors(world)), 31)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertFalse(
            any("modules/pf2e-ap204-stage-fright/" in w for w in warnings),
            f"Expected 459/459 local AP204 assets to resolve without warnings, got: {warnings[:5]}",
        )
        self.assertTrue(
            any("pf2e-ap204-206-curtain-call" in w or "Curtain" in w for w in warnings),
            f"Expected external module asset warning for 13 external refs, got: {warnings}",
        )

        # 165 placed tokens with hp_max > 0 (151 NPC + 14 HP hazards); 0 on loot & Thunderclap Rune
        bubble_units = [u for u in get_unit_entities(world) if get_component(u, "comp_stat_bubble.gd") is not None]
        self.assertEqual(len(bubble_units), 165, f"Expected 165 PF2e HP stat bubbles, got {len(bubble_units)}")
        for u in bubble_units:
            assert_valid_stat_bubble_comp(self, u, expected_auto_bridge=False)

        for trune in find_units_by_name(world, "Thunderclap Rune"):
            assert_no_stat_bubble_comp(self, trune)

        # Ground truths: Desert Giant (Honor Guard actor) on The Choke Level Two, Mocking Puppets, Cruel Welcome, Frightened Actor, Furnerico
        dg_tokens = find_units_by_name(world, "Desert Giant", floor_name="The Choke Level Two")
        self.assertEqual(len(dg_tokens), 16)
        dg_hps: list[int] = []
        for dg in dg_tokens:
            sb = assert_valid_stat_bubble_comp(self, dg, expected_auto_bridge=False, allowed_hp_cur=(185, 205), expected_hp_max=185, expected_ac=27)
            dg_hps.append(int(sb["hp_cur"]))
        self.assertEqual(dg_hps.count(205), 4)
        self.assertEqual(dg_hps.count(185), 12)

        mp_tokens = find_units_by_name(world, "Mocking Puppets", floor_name="Under the Theater")
        self.assertEqual(len(mp_tokens), 2)
        for mp in mp_tokens:
            assert_valid_stat_bubble_comp(self, mp, expected_auto_bridge=False, expected_hp_cur=70, expected_hp_max=70, expected_ac=30)

        cw_tokens = find_units_by_name(world, "Cruel Welcome")
        self.assertEqual(len(cw_tokens), 12)
        for cw in cw_tokens:
            assert_valid_stat_bubble_comp(self, cw, expected_auto_bridge=False, expected_hp_cur=66, expected_hp_max=66, expected_ac=27)

        fa_tokens = find_units_by_name(world, "Frightened Actor")
        self.assertGreaterEqual(len(fa_tokens), 1)
        for fa in fa_tokens:
            assert_valid_stat_bubble_comp(self, fa, expected_auto_bridge=False, expected_hp_cur=4, expected_hp_max=28, expected_ac=18)

        furn_tokens = find_units_by_name(world, "Furnerico", floor_name="Wormwood's Warehouse")
        self.assertEqual(len(furn_tokens), 2, f"Expected 2 Furnerico tokens on Wormwood's Warehouse, got {len(furn_tokens)}")
        for ft in furn_tokens:
            assert_valid_stat_bubble_comp(self, ft, expected_auto_bridge=False, expected_hp_max=320)

    def test_t4_w2_real_pf2e_ap204_repacked_zip_and_parity(self) -> None:
        if self.pf2e_extract_error is not None:
            self.fail(f"PF2e .7z extraction failed: {self.pf2e_extract_error}")
        self._require_external(
            self.pf2e_repacked_zip is not None and "t4_w2" in self.batch_real.results and "t4_w1" in self.batch_real.results,
            "<FUVTT_PF2E_7Z>",
            "FUVTT_PF2E_7Z",
        )
        assert self.pf2e_repacked_zip is not None
        res_zip = self.batch_real.results["t4_w2"]
        res_dir = self.batch_real.results["t4_w1"]

        ins_zip = assert_valid_inspect_ok(self, res_zip, self.pf2e_repacked_zip)
        ins_dir = res_dir.inspect_result
        assert ins_dir is not None
        self.assertEqual(ins_zip["counts"]["maps"], ins_dir["counts"]["maps"])
        self.assertEqual(ins_zip["unique_images"], ins_dir["unique_images"])

        w_zip = assert_valid_practice_world_v3(self, res_zip)
        w_dir = assert_valid_practice_world_v3(self, res_dir)
        assert res_zip.prepare_result is not None and res_dir.prepare_result is not None
        self.assertEqual(res_zip.prepare_result["counts"]["assets"], res_dir.prepare_result["counts"]["assets"])
        zip_warnings = [str(w) for w in res_zip.host_trace.get("warnings", [])]
        dir_warnings = [str(w) for w in res_dir.host_trace.get("warnings", [])]
        dir_info_warnings = [w for w in dir_warnings if w.startswith("已从解压目录 module.json 导入")]
        self.assertEqual(len(dir_info_warnings), 1, f"Expected 1 dir-mode info warning in {dir_warnings!r}")
        non_dir_warnings = [w for w in dir_warnings if not w.startswith("已从解压目录 ")]
        self.assertEqual(zip_warnings, non_dir_warnings)
        assert_pf2e_system_isolation(self, w_zip)

        self.assertEqual([f["name"] for f in get_floors(w_zip)], [f["name"] for f in get_floors(w_dir)])
        self.assertEqual(len(get_obstacle_entities(w_zip, kind="wall")), len(get_obstacle_entities(w_dir, kind="wall")))
        self.assertEqual(len(get_obstacle_entities(w_zip, kind="door")), len(get_obstacle_entities(w_dir, kind="door")))
        zip_bubbles = [u for u in get_unit_entities(w_zip) if get_component(u, "comp_stat_bubble.gd") is not None]
        self.assertEqual(len(zip_bubbles), 165)
        for u in zip_bubbles:
            assert_valid_stat_bubble_comp(self, u, expected_auto_bridge=False)

    def test_t4_w3_synthetic_pf2e_pc_npc_hazard_loot_delta_workload(self) -> None:
        res = self.batch_synth.results["t4_w3"]
        assert_valid_inspect_ok(self, res, self.sample_paths["t4_w3"])
        world = assert_valid_practice_world_v3(self, res)
        assert_pf2e_system_isolation(self, world)
        self.assertGreaterEqual(len(get_obstacle_entities(world, kind="wall")), 1)
        self.assertGreaterEqual(len(get_obstacle_entities(world, kind="door")), 1)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Valeros")[0], expected_auto_bridge=False, expected_hp_cur=42, expected_hp_max=48, expected_shield=5, expected_ac=21)
        assert_valid_stat_bubble_comp(self, [u for u in find_units_by_name(world, "Stage Rogue") if u["display_name"] == "Stage Rogue"][0], expected_auto_bridge=False, expected_hp_cur=85, expected_hp_max=85, expected_ac=24)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Bruised Rogue")[0], expected_auto_bridge=False, expected_hp_cur=19, expected_hp_max=85, expected_shield=4, expected_ac=21)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Mocking Puppets")[0], expected_auto_bridge=False, expected_hp_cur=70, expected_hp_max=70, expected_ac=30)
        for trune in find_units_by_name(world, "Thunderclap Rune"):
            assert_no_stat_bubble_comp(self, trune)
        for loot in find_units_by_name(world, "Props Chest"):
            assert_no_stat_bubble_comp(self, loot)

    def test_t4_w4a_real_dnd_bgdia_zip_regression(self) -> None:
        self._require_external(
            self.bgdia_zip_path is not None and "t4_w4a" in self.batch_real.results,
            "<FUVTT_BGDIA_ZIP>",
            "FUVTT_BGDIA_ZIP",
        )
        assert self.bgdia_zip_path is not None
        res = self.batch_real.results["t4_w4a"]
        ins = assert_valid_inspect_ok(self, res, self.bgdia_zip_path)
        self.assertEqual(ins["counts"]["maps"], 31)
        self.assertGreaterEqual(ins["counts"]["doors"], 123)

        world = assert_valid_practice_world_v3(self, res)
        assert_world_byte_budgets(self, res, probe_mode=True)
        self.assertEqual(len(get_floors(world)), 31)
        self.assertGreaterEqual(len(get_unit_entities(world)), 616)
        self.assertGreaterEqual(len(get_obstacle_entities(world, kind="door")), 118)
        self.assertGreaterEqual(len(get_obstacle_entities(world, kind="wall")), 31)

        # Representative AC/HP regressions (placed tokens check comp_monster_statblock; unplaced actors check actor preservation)
        assert_valid_monster_statblock_comp(self, find_units_by_name(world, "Fist of Bane", exact=True)[0], expected_ac=18, expected_hp_max=22)
        assert_valid_monster_statblock_comp(self, find_units_by_name(world, "Skeleton", exact=True)[0], expected_hp_max=13)
        assert_valid_monster_statblock_comp(self, find_units_by_name(world, "Tormentor", exact=True)[0], expected_ac=21, expected_hp_max=60)
        assert_actor_preserved(self, world, "Horned Devil", expected_ac=18, expected_hp=178, expected_cr=11)
        assert_actor_preserved(self, world, "Scavenger", expected_ac=20, expected_hp=150)
        assert_actor_preserved(self, world, "Demon Grinder", expected_ac=19, expected_hp=200)
        assert_actor_preserved(self, world, "Devil's Ride", expected_ac=23, expected_hp=30)
        assert_actor_preserved(self, world, "Golden Doom", expected_ac=19, expected_hp=200)

        # 4 real sparse actorData.data.attributes.hp overrides in bgdia.zip
        dead_trav = find_units_by_name(world, "Dead Traveler", floor_name="Bone Brambles")[0]
        assert_valid_stat_bubble_comp(self, dead_trav, expected_auto_bridge=True, expected_hp_cur=0, expected_hp_max=13, expected_shield=0)

        alazub = find_units_by_name(world, "Alazub", floor_name="Side View of the Scab")[0]
        assert_valid_stat_bubble_comp(self, alazub, expected_auto_bridge=True, expected_hp_cur=25, expected_hp_max=110, expected_shield=0)

        corpse = find_units_by_name(world, "Corpse", floor_name="Dungeon of the Dead Three")[0]
        assert_valid_stat_bubble_comp(self, corpse, expected_auto_bridge=True, expected_hp_cur=0, expected_hp_max=4)

        warhorse = find_units_by_name(world, "Warhorse", floor_name="Idyllglen - Chapter 4")[0]
        assert_valid_stat_bubble_comp(self, warhorse, expected_auto_bridge=True, expected_hp_cur=19, expected_hp_max=19)

        # No spells/items materialized as entities
        entity_names = {e.get("display_name") for e in get_entities(world)}
        self.assertNotIn("Chain Mail", entity_names)
        self.assertNotIn("Fireball", entity_names)

    def test_t4_w4b_full_dnd_pc_sheet_monster_statblock_stat_bubble_workload(self) -> None:
        res = self.batch_synth.results["t4_w4b"]
        assert_valid_inspect_ok(self, res, self.sample_paths["t4_w4b"])
        world = assert_valid_practice_world_v3(self, res)
        assert_world_byte_budgets(self, res, probe_mode=True)
        cards = assert_valid_dnd_character_sheet_module(self, world, min_cards=3, max_cards=3, require_placed_link=True)
        assert_pc_statblock_mutual_exclusion(self, world)
        assert_module_enable_guidance_warning(self, res)

        elrond = find_units_by_name(world, "Elrond")[0]
        lyra = find_units_by_name(world, "Lyra")[0]
        self.assertEqual(find_dnd_card_by_name(world, "Elrond")[1]["entity_uid"], elrond["id"])  # type: ignore[index]
        self.assertEqual(find_dnd_card_by_name(world, "Lyra")[1]["entity_uid"], lyra["id"])  # type: ignore[index]
        self.assertEqual(find_dnd_card_by_name(world, "Garrick")[1]["entity_uid"], "")  # type: ignore[index]

        assert_valid_stat_bubble_comp(self, elrond, expected_auto_bridge=True, expected_hp_cur=55, expected_hp_max=60, expected_shield=5, expected_ac=19)
        assert_valid_stat_bubble_comp(self, lyra, expected_auto_bridge=True, expected_hp_cur=39, expected_hp_max=42, expected_ac=16)

        gob = find_units_by_name(world, "Goblin Boss")[0]
        assert_valid_monster_statblock_comp(self, gob, expected_name="Goblin Boss", expected_hp_max=21, expected_ac=17, expected_size="Small")
        assert_valid_stat_bubble_comp(self, gob, expected_auto_bridge=True, expected_hp_cur=21, expected_hp_max=21, expected_ac=17)

        oni = find_units_by_name(world, "Wounded Oni")[0]
        assert_valid_monster_statblock_comp(self, oni, expected_name="Oni", expected_hp_max=110, expected_size="Large")
        assert_valid_stat_bubble_comp(self, oni, expected_auto_bridge=True, expected_hp_cur=47, expected_hp_max=110, expected_shield=10, expected_ac=18)

    def test_t4_w5_end_to_end_validate_build_verify_host(self) -> None:
        assert self.session.run_dir is not None
        iso_cfg = build_iso_workspace_config(self.session.run_dir / "t4_w5_iso", base_cfg=self.session.cfg)
        rep = validate_mod_dir(iso_cfg.mods_dir / "fvtt-world-importer", mod_name="fvtt-world-importer", sdk_dir=iso_cfg.sdk_dir)
        self.assertTrue(rep.ok, f"validate failed: {rep.errors}")
        art = build_mod("fvtt-world-importer", config=iso_cfg, bump_dev=False)
        self.assertEqual(validate_zip_archive(art.zip_path), [])

        v_dnd = verify_mod_with_host("fvtt-world-importer", config=iso_cfg, sample_path=self.sample_paths["t4_w4b"], timeout_seconds=120)
        self.assertTrue(v_dnd.ok, f"verify-host D&D failed: {v_dnd.failures}, logs={v_dnd.log_errors}")

        v_pf = verify_mod_with_host("fvtt-world-importer", config=iso_cfg, sample_path=self.sample_paths["t4_w3"], timeout_seconds=120)
        self.assertTrue(v_pf.ok, f"verify-host PF2e failed: {v_pf.failures}, logs={v_pf.log_errors}")
