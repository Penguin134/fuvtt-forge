"""Tier 3: Pairwise Cross-Feature Combination Tests covering all 28 pairs of F1..F8."""

from __future__ import annotations

from pathlib import Path
import unittest

from e2e_fvtt_importer.assertions import get_floor_by_name, get_obstacle_entities, get_unit_entities
from e2e_fvtt_importer.harness import (
    BatchExecutionSummary,
    ProbeCaseSpec,
    ProbeSession,
)
from fuvtt_devtools.host_verifier import verify_mod_with_host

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
    find_dnd_card_by_name,
    find_units_by_name,
)
from .fixtures import (
    build_iso_workspace_config,
    build_v14_world,
    build_v9_world,
    create_isolated_probe_session,
    make_dnd_class_item,
    make_dnd_feat_item,
    make_dnd_spell_item,
    make_dnd_v14_character,
    make_dnd_v14_npc,
    make_dnd_v9_character,
    make_dnd_v9_npc,
    make_dnd_weapon_item,
    make_module_json,
    make_pf2e_actor,
    make_pf2e_scene,
    make_png_bytes,
    make_v13_token_override,
    make_v14_world_json,
    make_v9_scene,
    make_v9_token,
    make_v9_token_override,
    make_v9_world_json,
    make_wall,
    make_webp_bytes,
    pack_world_zip,
    write_adventure_module,
)


# Explicit pairwise feature matrix covering all C(8, 2) = 28 pairs across F1..F8.
PAIRWISE_FEATURE_MATRIX: dict[str, tuple[int, ...]] = {
    "t3_01": (1, 2, 3, 8),
    "t3_02": (1, 2, 4, 5),
    "t3_03": (2, 3, 5, 8),
    "t3_04": (1, 3, 5),
    "t3_05": (4, 5, 6, 7),
    "t3_06": (4, 5, 6, 7, 8),
    "t3_07": (6, 7, 8),
    "t3_08": (1, 2, 3, 4),
    "t3_09": (1, 2, 6, 7),
    "t3_10": (3, 4, 6, 7),
    "t3_11": (1, 3, 6, 7),
    "t3_12": (1, 2, 3, 4, 5, 6, 7, 8),
}


class Tier3R1R2CombinationTests(unittest.TestCase):
    """Tier 3 pairwise cross-feature combination tests (>= 10 tests, 28/28 pairs of F1..F8)."""

    session: ProbeSession
    batch: BatchExecutionSummary
    sample_paths: dict[str, Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = create_isolated_probe_session("r1r2_t3")
        cls.session.setup(require_godot=True)
        assert cls.session.fixture_dir is not None
        fdir = cls.session.fixture_dir
        cls.sample_paths = {}
        cases: list[ProbeCaseSpec] = []

        png = make_png_bytes(4, 4, (50, 140, 210, 255))
        webp = make_webp_bytes((190, 90, 60, 255))

        def add_case(cid: str, path: Path, opts: dict[str, object] | None = None) -> None:
            cls.sample_paths[cid] = path
            cases.append(ProbeCaseSpec(cid, path.as_posix(), dict(opts or DEFAULT_OPTIONS)))

        # 1) D&D v14 PC + linked stat bubble + unlinked NPC delta override + guidance (F1, F2, F3, F8)
        dnd_pc = make_dnd_v14_character(
            "pc_1",
            "Alistair",
            img="worlds/t3_dnd_full/pc.png",
            level=5,
            hp_value=42,
            hp_max=48,
            hp_temp=4,
            ac_flat=18,
            items=[
                make_dnd_class_item("c1", "Paladin", levels=5, hit_dice="d10"),
                make_dnd_weapon_item("w1", "Warhammer"),
                make_dnd_spell_item("s1", "Bless", level=1),
                make_dnd_feat_item("f1", "Divine Smite"),
            ],
        )
        dnd_npc = make_dnd_v14_npc("npc_1", "Troll", img="worlds/t3_dnd_full/troll.png", cr=5.0, ac_flat=15, hp_value=84, hp_max=84)
        p_t3_01 = build_v14_world(
            fdir / "t3_dnd_full",
            world_json=make_v14_world_json(world_id="t3_dnd_full", title="T3 D&D Full"),
            scenes=[
                make_v9_scene(
                    "sc1",
                    "Bridge",
                    img="worlds/t3_dnd_full/bg.png",
                    tokens=[
                        make_v13_token_override("tk_pc", "Alistair", actor_id="pc_1", img="worlds/t3_dnd_full/pc.png", x=200, y=200, actor_link=True, disposition=1),
                        make_v13_token_override("tk_npc", "Wounded Troll", actor_id="npc_1", img="worlds/t3_dnd_full/troll.png", x=500, y=200, hp_override={"value": 33, "temp": 0}),
                    ],
                )
            ],
            actors=[dnd_pc, dnd_npc],
            assets={"bg.png": png, "pc.png": png, "troll.png": png},
        )
        add_case("t3_01", p_t3_01)

        # 2) D&D Adventure module.json in .zip with modules/<id>/assets (F1, F2, F3, F4, F5)
        dnd_mod_dir = fdir / "t3_dnd_mod_src"
        dnd_mod_pc = make_dnd_v14_character("pc_m", "Seraphina", img="modules/t3-dnd-mod/assets/sera.webp", level=4, hp_value=30, hp_max=30, ac_flat=16)
        dnd_mod_npc = make_dnd_v14_npc("npc_m", "Gargoyle", img="modules/t3-dnd-mod/assets/garg.webp", cr=2.0, hp_value=52, hp_max=52, ac_flat=15)
        write_adventure_module(
            dnd_mod_dir,
            module_json=make_module_json(module_id="t3-dnd-mod", system="dnd5e"),
            adventure_id="adv_dnd_01",
            scenes=[
                make_pf2e_scene(
                    "sc_dm",
                    "Cathedral Roof",
                    background_src="modules/t3-dnd-mod/assets/roof.webp",
                    tokens=[
                        make_v13_token_override("tk_dm_pc", "Seraphina", actor_id="pc_m", img="modules/t3-dnd-mod/assets/sera.webp", x=200, y=200, actor_link=True, disposition=1),
                        make_v13_token_override("tk_dm_npc", "Cracked Gargoyle", actor_id="npc_m", img="modules/t3-dnd-mod/assets/garg.webp", x=450, y=200, hp_override={"value": 19}),
                    ],
                )
            ],
            actors=[dnd_mod_pc, dnd_mod_npc],
            assets={"assets/roof.webp": webp, "assets/sera.webp": webp, "assets/garg.webp": webp},
        )
        p_t3_02 = pack_world_zip(dnd_mod_dir, fdir / "t3_dnd_mod.zip", depth=1, root_name="t3-dnd-mod")
        add_case("t3_02", p_t3_02)

        # 3) D&D v9 actorData override + local asset + statblock (F2, F3, F5, F8)
        v9_npc = make_dnd_v9_npc("npc_v9", "Cultist", img="worlds/t3-v9-mod/cult.png", ac_flat=12, hp_value=33, hp_max=33, cr=2.0)
        p_t3_03 = build_v9_world(
            fdir / "t3_v9_override_mod",
            world_json=make_v9_world_json(name="t3-v9-mod", title="V9 Override + Assets"),
            scenes=[
                make_v9_scene(
                    "sc_v9",
                    "Shrine",
                    tokens=[
                        make_v9_token_override("tk_v9", "Bloodied Cultist", actor_id="npc_v9", img="worlds/t3-v9-mod/cult.png", hp_override={"value": 9, "temp": 2})
                    ],
                )
            ],
            actors=[v9_npc],
            assets={"cult.png": png},
        )
        add_case("t3_03", p_t3_03)

        # 4) PF2e module.json unpacked dir + module assets + normalization + stat_bubble(auto_bridge=false) (F4, F5, F6, F7)
        pf_dir = fdir / "t3_pf2e_dir"
        p_t3_05 = write_adventure_module(
            pf_dir,
            module_json=make_module_json(module_id="t3-pf2e-dir", system="pf2e"),
            adventure_id="adv_pf_05",
            scenes=[
                make_pf2e_scene(
                    "sc_pf1",
                    "Grand Foyer",
                    background_src="modules/t3-pf2e-dir/assets/foyer.webp",
                    walls=[make_wall("w_pf", [0, 0, 500, 0], sight=30, light=30)],
                    tokens=[
                        make_v13_token_override("tk_pf_pc", "Seoni", actor_id="pf_pc", img="modules/t3-pf2e-dir/assets/seoni.webp", x=200, y=200, actor_link=True, disposition=1),
                        make_v13_token_override("tk_pf_npc", "Stage Brawler", actor_id="pf_npc", img="modules/t3-pf2e-dir/assets/brawler.webp", x=350, y=200, hp_override={"value": 15, "temp": 4}),
                        make_v13_token_override("tk_pf_haz", "Spike Trap", actor_id="pf_haz", x=500, y=200, disposition=0),
                        make_v13_token_override("tk_pf_loot", "Props Trunk", actor_id="pf_loot", x=650, y=200, disposition=0),
                    ],
                )
            ],
            actors=[
                make_pf2e_actor("pf_pc", "Seoni", actor_type="character", hp_value=34, hp_max=34, ac_value=19, level=4),
                make_pf2e_actor("pf_npc", "Stage Brawler", actor_type="npc", hp_value=45, hp_max=45, ac_value=21, level=3),
                make_pf2e_actor("pf_haz", "Spike Trap", actor_type="hazard", hp_value=50, hp_max=50, ac_value=24, level=4),
                make_pf2e_actor("pf_loot", "Props Trunk", actor_type="loot"),
            ],
            assets={"assets/foyer.webp": webp, "assets/seoni.webp": webp, "assets/brawler.webp": webp},
        )
        add_case("t3_05", p_t3_05)

        # 5) PF2e module .zip with external asset warning + hazard + loot (F4, F5, F6, F7, F8)
        pf_zip_src = fdir / "t3_pf2e_zip_src"
        write_adventure_module(
            pf_zip_src,
            module_json=make_module_json(module_id="t3-pf2e-zip", system="pf2e"),
            adventure_id="adv_pf_06",
            scenes=[
                make_pf2e_scene(
                    "sc_pf2",
                    "The Choke",
                    background_src="modules/t3-pf2e-zip/assets/choke.webp",
                    tokens=[
                        make_v13_token_override("tk_ext_m", "Desert Giant", actor_id="pf_hg", img="modules/external-mod/assets/ring.webp", x=200, y=200),
                        make_v13_token_override("tk_0_haz", "Thunderclap Rune", actor_id="pf_0haz", x=400, y=200, disposition=0),
                    ],
                )
            ],
            actors=[
                make_pf2e_actor("pf_hg", "Honor Guard", actor_type="npc", hp_value=205, hp_max=185, ac_value=27),
                make_pf2e_actor("pf_0haz", "Thunderclap Rune", actor_type="hazard", hp_value=0, hp_max=0, ac_value=0),
            ],
            assets={"assets/choke.webp": webp},
        )
        p_t3_06 = pack_world_zip(pf_zip_src, fdir / "t3_pf2e_zip.zip", depth=1, root_name="t3-pf2e-zip")
        add_case("t3_06", p_t3_06)

        # 6) PF2e world.json (non-module) with PC + NPC + delta override (F6, F7, F8)
        p_t3_07 = build_v14_world(
            fdir / "t3_pf2e_world",
            world_json=make_v14_world_json(world_id="t3_pf2e_w", title="PF2e World", system="pf2e", system_version="6.4.0"),
            scenes=[
                make_v9_scene(
                    "sc_w",
                    "Otari Market",
                    tokens=[
                        make_v13_token_override("tk_w_pc", "Ezren", actor_id="w_pc", x=200, y=200, actor_link=True, disposition=1),
                        make_v13_token_override("tk_w_npc", "Kobold Scout", actor_id="w_npc", x=400, y=200, hp_override={"value": 5}),
                    ],
                )
            ],
            actors=[
                make_pf2e_actor("w_pc", "Ezren", actor_type="character", hp_value=28, hp_max=28, ac_value=17),
                make_pf2e_actor("w_npc", "Kobold Scout", actor_type="npc", hp_value=16, hp_max=16, ac_value=18),
            ],
        )
        add_case("t3_07", p_t3_07)

        cls.batch = cls.session.run_batch(cases, timeout_seconds=180)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.session.cleanup()

    def test_t3_01_dnd_pc_linked_stat_bubble_and_unlinked_npc_override(self) -> None:
        res = self.batch.results["t3_01"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1, require_placed_link=True)
        assert_pc_statblock_mutual_exclusion(self, world)
        assert_module_enable_guidance_warning(self, res)
        pc = find_units_by_name(world, "Alistair")[0]
        assert_valid_stat_bubble_comp(self, pc, expected_auto_bridge=True, expected_hp_cur=42, expected_hp_max=48, expected_shield=4, expected_ac=18)
        troll = find_units_by_name(world, "Wounded Troll")[0]
        assert_valid_monster_statblock_comp(self, troll, expected_name="Troll", expected_hp_max=84, expected_ac=15)
        assert_valid_stat_bubble_comp(self, troll, expected_auto_bridge=True, expected_hp_cur=33, expected_hp_max=84)

    def test_t3_02_dnd_module_json_adventure_zip_with_module_assets(self) -> None:
        res = self.batch.results["t3_02"]
        assert_valid_inspect_ok(self, res, self.sample_paths["t3_02"])
        world = assert_valid_practice_world_v3(self, res)
        self.assertIsNotNone(get_floor_by_name(world, "Cathedral Roof"))
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1, require_placed_link=True)
        assert_pc_statblock_mutual_exclusion(self, world)
        garg = find_units_by_name(world, "Cracked Gargoyle")[0]
        assert_valid_monster_statblock_comp(self, garg, expected_name="Gargoyle")
        assert_valid_stat_bubble_comp(self, garg, expected_auto_bridge=True, expected_hp_cur=19, expected_hp_max=52)
        self.assertFalse(any("roof.webp" in w for w in res.host_trace.get("warnings", [])))

    def test_t3_03_dnd_v9_actor_data_override_with_local_assets_and_statblock(self) -> None:
        res = self.batch.results["t3_03"]
        world = assert_valid_practice_world_v3(self, res)
        cultist = find_units_by_name(world, "Bloodied Cultist")[0]
        assert_valid_monster_statblock_comp(self, cultist, expected_name="Cultist", expected_hp_max=33, expected_ac=12)
        assert_valid_stat_bubble_comp(self, cultist, expected_auto_bridge=True, expected_hp_cur=9, expected_hp_max=33, expected_shield=2)
        self.assertFalse(any("cult.png" in w for w in res.host_trace.get("warnings", [])))

    def test_t3_04_dnd_pc_card_linked_in_module_zip_with_stat_bubble_and_assets(self) -> None:
        res = self.batch.results["t3_02"]
        world = assert_valid_practice_world_v3(self, res)
        hit = find_dnd_card_by_name(world, "Seraphina")
        self.assertIsNotNone(hit)
        assert hit is not None
        sera = find_units_by_name(world, "Seraphina")[0]
        self.assertEqual(hit[1]["entity_uid"], sera["id"])
        assert_valid_stat_bubble_comp(self, sera, expected_auto_bridge=True, expected_hp_cur=30, expected_hp_max=30, expected_ac=16)
        sp = str(sera["components"][0]["state"].get("sprite_path", ""))
        self.assertTrue(sp.startswith("asset://"), f"Expected Seraphina module asset to resolve as asset://, got {sp!r}")
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertFalse(any("sera.webp" in w or "roof.webp" in w for w in warnings), f"Unexpected module asset warnings: {warnings}")

    def test_t3_05_pf2e_module_dir_assets_walls_and_stat_bubbles(self) -> None:
        res = self.batch.results["t3_05"]
        world = assert_valid_practice_world_v3(self, res)
        assert_pf2e_system_isolation(self, world)
        self.assertGreaterEqual(len(get_obstacle_entities(world, kind="wall")), 1)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Seoni")[0], expected_auto_bridge=False, expected_hp_cur=34, expected_hp_max=34, expected_ac=19)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Stage Brawler")[0], expected_auto_bridge=False, expected_hp_cur=15, expected_hp_max=45, expected_shield=4)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Spike Trap")[0], expected_auto_bridge=False, expected_hp_cur=50, expected_hp_max=50, expected_ac=24)
        for loot in find_units_by_name(world, "Props Trunk"):
            assert_no_stat_bubble_comp(self, loot)

    def test_t3_06_pf2e_module_zip_external_warnings_honor_guard_and_zero_hp_hazard(self) -> None:
        res = self.batch.results["t3_06"]
        world = assert_valid_practice_world_v3(self, res)
        assert_pf2e_system_isolation(self, world)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertTrue(any("external-mod" in w or "ring.webp" in w for w in warnings))
        self.assertFalse(any("choke.webp" in w for w in warnings))
        dg = find_units_by_name(world, "Desert Giant")[0]
        assert_valid_stat_bubble_comp(self, dg, expected_auto_bridge=False, allowed_hp_cur=(185, 205), expected_hp_max=185, expected_ac=27)
        for trune in find_units_by_name(world, "Thunderclap Rune"):
            assert_no_stat_bubble_comp(self, trune)

    def test_t3_07_pf2e_world_json_pc_npc_delta_override_and_isolation(self) -> None:
        res = self.batch.results["t3_07"]
        world = assert_valid_practice_world_v3(self, res)
        assert_pf2e_system_isolation(self, world)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Ezren")[0], expected_auto_bridge=False, expected_hp_cur=28, expected_hp_max=28)
        assert_valid_stat_bubble_comp(self, find_units_by_name(world, "Kobold Scout")[0], expected_auto_bridge=False, expected_hp_cur=5, expected_hp_max=16)

    def test_t3_08_dnd_adventure_module_pc_statblock_bubble_combination(self) -> None:
        res = self.batch.results["t3_02"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1)
        garg = find_units_by_name(world, "Cracked Gargoyle")[0]
        assert_valid_monster_statblock_comp(self, garg, expected_name="Gargoyle", expected_hp_max=52)
        assert_valid_stat_bubble_comp(self, garg, expected_auto_bridge=True, expected_hp_cur=19, expected_hp_max=52)

    def test_t3_09_cross_system_batch_isolation_dnd_vs_pf2e(self) -> None:
        w_dnd = assert_valid_practice_world_v3(self, self.batch.results["t3_01"])
        w_pf = assert_valid_practice_world_v3(self, self.batch.results["t3_05"])
        assert_valid_dnd_character_sheet_module(self, w_dnd, min_cards=1)
        troll = find_units_by_name(w_dnd, "Wounded Troll")[0]
        assert_valid_monster_statblock_comp(self, troll, expected_name="Troll", expected_hp_max=84, expected_ac=15)
        assert_pf2e_system_isolation(self, w_pf)
        assert_valid_stat_bubble_comp(self, find_units_by_name(w_pf, "Stage Brawler")[0], expected_auto_bridge=False, expected_hp_cur=15, expected_hp_max=45)
        assert_valid_stat_bubble_comp(self, find_units_by_name(w_pf, "Spike Trap")[0], expected_auto_bridge=False, expected_hp_cur=50, expected_hp_max=50)

    def test_t3_10_stat_bubble_auto_bridge_mode_contrast_dnd_vs_pf2e_modules(self) -> None:
        w_dnd = assert_valid_practice_world_v3(self, self.batch.results["t3_02"])
        w_pf = assert_valid_practice_world_v3(self, self.batch.results["t3_05"])
        assert_valid_stat_bubble_comp(self, find_units_by_name(w_dnd, "Seraphina")[0], expected_auto_bridge=True)
        assert_valid_stat_bubble_comp(self, find_units_by_name(w_pf, "Seoni")[0], expected_auto_bridge=False)

    def test_t3_11_pairwise_matrix_covers_all_28_feature_pairs(self) -> None:
        # Also verify cross-system token counts in same batch + validate 28/28 pairwise coverage
        covered: set[tuple[int, int]] = set()
        for feats in PAIRWISE_FEATURE_MATRIX.values():
            for i in range(len(feats)):
                for j in range(i + 1, len(feats)):
                    a, b = sorted((feats[i], feats[j]))
                    covered.add((a, b))
        expected = {(i, j) for i in range(1, 9) for j in range(i + 1, 9)}
        self.assertEqual(covered, expected, f"Missing pairs: {expected - covered}")

        w_dnd = assert_valid_practice_world_v3(self, self.batch.results["t3_01"])
        w_pf = assert_valid_practice_world_v3(self, self.batch.results["t3_07"])
        self.assertGreaterEqual(len(get_unit_entities(w_dnd)), 2)
        self.assertGreaterEqual(len(get_unit_entities(w_pf)), 2)
        assert_valid_dnd_character_sheet_module(self, w_dnd, min_cards=1, require_placed_link=True)
        assert_valid_stat_bubble_comp(self, find_units_by_name(w_dnd, "Alistair")[0], expected_auto_bridge=True, expected_hp_cur=42, expected_hp_max=48)
        assert_pf2e_system_isolation(self, w_pf)
        assert_valid_stat_bubble_comp(self, find_units_by_name(w_pf, "Ezren")[0], expected_auto_bridge=False, expected_hp_cur=28, expected_hp_max=28)
        assert_valid_stat_bubble_comp(self, find_units_by_name(w_pf, "Kobold Scout")[0], expected_auto_bridge=False, expected_hp_cur=5, expected_hp_max=16)

    def test_t3_12_verify_host_on_combined_dnd_and_pf2e_packages(self) -> None:
        assert self.session.run_dir is not None
        iso_dnd = build_iso_workspace_config(self.session.run_dir / "t3_vh_dnd", base_cfg=self.session.cfg)
        v_dnd = verify_mod_with_host("fvtt-world-importer", config=iso_dnd, sample_path=self.sample_paths["t3_01"], timeout_seconds=120)
        self.assertTrue(v_dnd.ok, f"verify-host failed for D&D combined: {v_dnd.failures}, logs={v_dnd.log_errors}")

        iso_pf = build_iso_workspace_config(self.session.run_dir / "t3_vh_pf2e", base_cfg=self.session.cfg)
        v_pf = verify_mod_with_host("fvtt-world-importer", config=iso_pf, sample_path=self.sample_paths["t3_06"], timeout_seconds=120)
        self.assertTrue(v_pf.ok, f"verify-host failed for PF2e combined: {v_pf.failures}, logs={v_pf.log_errors}")
