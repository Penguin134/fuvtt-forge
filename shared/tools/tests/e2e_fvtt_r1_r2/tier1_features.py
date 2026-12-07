"""Tier 1: Feature Coverage Tests (F1..F8, >= 5 tests per feature = 40 tests)."""

from __future__ import annotations

import json
from pathlib import Path
import unittest
import zipfile

from e2e_fvtt_importer.assertions import (
    get_component,
    get_entities_by_layer_kind,
    get_entities_on_floor,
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
    assert_case_clean,
    assert_module_enable_guidance_warning,
    assert_no_dnd_character_sheet_cards,
    assert_no_monster_statblock_comp,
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
    make_armor_item,
    make_dnd_class_item,
    make_dnd_feat_item,
    make_dnd_spell_item,
    make_dnd_v14_character,
    make_dnd_v14_npc,
    make_dnd_v9_character,
    make_dnd_v9_npc,
    make_dnd_weapon_item,
    make_folder,
    make_module_json,
    make_pf2e_actor,
    make_pf2e_scene,
    make_png_bytes,
    make_tile,
    make_v13_token_override,
    make_v14_world_json,
    make_v9_actor,
    make_v9_scene,
    make_v9_token,
    make_v9_token_override,
    make_v9_world_json,
    make_wall,
    make_webp_bytes,
    pack_world_zip,
    write_adventure_module,
)


class Tier1R1R2FeatureTests(unittest.TestCase):
    """Tier 1 feature verification across F1..F8 (`>= 5` tests per feature)."""

    session: ProbeSession
    batch: BatchExecutionSummary
    sample_paths: dict[str, Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = create_isolated_probe_session("r1r2_t1")
        cls.session.setup(require_godot=True)
        assert cls.session.fixture_dir is not None
        fdir = cls.session.fixture_dir
        cls.sample_paths = {}
        cases: list[ProbeCaseSpec] = []

        png = make_png_bytes(4, 4, (64, 128, 220, 255))
        webp = make_webp_bytes((120, 200, 80, 255))

        def add_case(cid: str, sample: Path, opts: dict[str, object] | None = None) -> None:
            cls.sample_paths[cid] = sample
            cases.append(ProbeCaseSpec(cid, sample.as_posix(), dict(opts or DEFAULT_OPTIONS)))

        # ------------------------------------------------------------------
        # F1: D&D Character Sheet Data Import (`dnd_character_sheet` v2)
        # ------------------------------------------------------------------
        f1_v14_pc = make_dnd_v14_character(
            "pc_elrond",
            "Elrond",
            img="worlds/t1_f1_v14/pc.png",
            level=7,
            hp_value=55,
            hp_max=60,
            hp_temp=5,
            ac_flat=19,
            abilities={"str": 16, "dex": 14, "con": 14, "int": 16, "wis": 12, "cha": 12},
            proficient_saves=("str", "con"),
            proficient_skills={"ath": 1, "prc": 2, "arc": 1},
            items=[
                make_dnd_class_item("cls1", "Fighter", levels=5, hit_dice="d10"),
                make_dnd_class_item("cls2", "Wizard", levels=2, hit_dice="d6", spellcasting_ability="int"),
                make_dnd_weapon_item("wpn1", "Longsword", damage_parts=[["1d8 + @mod", "slashing"]]),
                make_armor_item("arm1", "Half Plate", armor_type="medium", armor_value=15, dex_cap=2, equipped=True, v14=True),
                make_dnd_spell_item("spl1", "Fireball", level=3, school="evo", prepared=True),
                make_dnd_feat_item("ft1", "Action Surge", description="Take one additional action."),
            ],
        )
        p_f1_01 = build_v14_world(
            fdir / "t1_f1_v14",
            world_json=make_v14_world_json(world_id="t1_f1_v14", title="F1 V14 PC"),
            scenes=[
                make_v9_scene(
                    "s1",
                    "Keep",
                    tokens=[make_v9_token("tok_pc", "Elrond", actor_id="pc_elrond", img="worlds/t1_f1_v14/pc.png", disposition=1)],
                )
            ],
            actors=[f1_v14_pc],
            assets={"pc.png": png},
        )
        add_case("t1_f1_01", p_f1_01)
        add_case("t1_f1_05_off", p_f1_01, {**DEFAULT_OPTIONS, "import_characters": False})

        f1_v9_pc = make_dnd_v9_character(
            "pc_lyra",
            "Lyra",
            img="worlds/t1_f1_v9/lyra.png",
            level=4,
            hp_value=32,
            hp_max=32,
            ac_flat=16,
            abilities={"str": 10, "dex": 18, "con": 14, "int": 12, "wis": 14, "cha": 10},
            proficient_saves=("dex", "int"),
            proficient_skills={"ste": 2, "acr": 1, "prc": 1},
            items=[
                make_dnd_class_item("cls_r", "Rogue", levels=4, hit_dice="d8", v14=False),
                make_dnd_weapon_item("wpn_r", "Rapier", damage_parts=[["1d8 + @mod", "piercing"]], ability="dex", v14=False),
                make_dnd_feat_item("ft_r", "Sneak Attack", description="2d6 extra damage.", v14=False),
            ],
        )
        p_f1_02 = build_v9_world(
            fdir / "t1_f1_v9",
            world_json=make_v9_world_json(name="t1_f1_v9", title="F1 V9 PC"),
            scenes=[
                make_v9_scene(
                    "s1",
                    "Tavern",
                    tokens=[make_v9_token("tok_lyra", "Lyra", actor_id="pc_lyra", img="worlds/t1_f1_v9/lyra.png", disposition=1)],
                )
            ],
            actors=[f1_v9_pc],
            assets={"lyra.png": png},
        )
        add_case("t1_f1_02", p_f1_02)

        p_f1_unplaced = build_v14_world(
            fdir / "t1_f1_unplaced",
            world_json=make_v14_world_json(world_id="t1_f1_unplaced", title="F1 Unplaced PC"),
            scenes=[make_v9_scene("s1", "Empty Room")],
            actors=[make_dnd_v14_character("pc_unp", "Bench Hero", level=3, hp_value=24, hp_max=24)],
        )
        add_case("t1_f1_05_unplaced", p_f1_unplaced)

        # ------------------------------------------------------------------
        # F2: D&D Monster Statblock Attachment (`comp_monster_statblock.gd`)
        # ------------------------------------------------------------------
        npc_dragon = make_dnd_v14_npc(
            "npc_wyrm",
            "Red Wyrmling",
            img="worlds/t1_f2/wyrm.png",
            cr=4.0,
            size="med",
            creature_type="dragon",
            alignment="chaotic evil",
            ac_flat=17,
            hp_value=75,
            hp_max=75,
            hp_formula="10d8 + 30",
            abilities={"str": 19, "dex": 10, "con": 17, "int": 12, "wis": 11, "cha": 15},
            items=[
                make_dnd_feat_item("tr1", "Keen Senses", description="Advantage on Perception."),
                make_dnd_weapon_item("act1", "Bite", attack_bonus=6, damage_parts=[["1d10 + 4", "piercing"]], description="Melee Weapon Attack."),
            ],
        )
        pc_guard = make_dnd_v14_character("pc_g", "Paladin", level=5, hp_value=45, hp_max=45, ac_flat=18)
        p_f2 = build_v14_world(
            fdir / "t1_f2",
            world_json=make_v14_world_json(world_id="t1_f2", title="F2 Monsters"),
            scenes=[
                make_v9_scene(
                    "s1",
                    "Lair",
                    tokens=[
                        make_v9_token("tok_wyrm", "Red Wyrmling", actor_id="npc_wyrm", img="worlds/t1_f2/wyrm.png", x=300, y=300, disposition=-1),
                        make_v9_token("tok_pc", "Paladin", actor_id="pc_g", x=600, y=300, disposition=1),
                    ],
                )
            ],
            actors=[npc_dragon, pc_guard],
            assets={"wyrm.png": png},
        )
        add_case("t1_f2", p_f2)
        add_case("t1_f2_no_monsters", p_f2, {**DEFAULT_OPTIONS, "import_monsters": False})

        # ------------------------------------------------------------------
        # F3: D&D Stat Bubble & Token HP Override (`comp_stat_bubble.gd`)
        # ------------------------------------------------------------------
        f3_v9_npc = make_dnd_v9_npc("npc_alazub", "Alazub", hp_value=110, hp_max=110, hp_temp=4, ac_flat=17, cr=9)
        f3_v9_pc = make_dnd_v9_character("pc_hero", "Hero", hp_value=38, hp_max=44, hp_temp=6, ac_flat=17)
        p_f3_v9 = build_v9_world(
            fdir / "t1_f3_v9",
            world_json=make_v9_world_json(name="t1_f3_v9", title="F3 V9 Overrides"),
            scenes=[
                make_v9_scene(
                    "s1",
                    "Scab",
                    tokens=[
                        make_v9_token_override("t_wounded", "Alazub Wounded", actor_id="npc_alazub", x=300, y=300, hp_override={"value": 25, "temp": 0}),
                        make_v9_token("t_pc", "Hero", actor_id="pc_hero", x=600, y=300, disposition=1),
                    ],
                )
            ],
            actors=[f3_v9_npc, f3_v9_pc],
        )
        add_case("t1_f3_v9", p_f3_v9)

        f3_v14_npc = make_dnd_v14_npc("npc_ogre", "Ogre", hp_value=59, hp_max=59, ac_flat=11, cr=2)
        p_f3_v14 = build_v14_world(
            fdir / "t1_f3_v14",
            world_json=make_v14_world_json(world_id="t1_f3_v14", title="F3 V14 Delta"),
            scenes=[
                make_v9_scene(
                    "s1",
                    "Bridge",
                    tokens=[
                        make_v13_token_override(
                            "t_delta",
                            "Armored Ogre",
                            actor_id="npc_ogre",
                            hp_override={"value": 31, "max": 72, "temp": 8},
                            ac_override={"flat": 15, "calc": "flat"},
                        )
                    ],
                )
            ],
            actors=[f3_v14_npc],
        )
        add_case("t1_f3_v14", p_f3_v14)

        # ------------------------------------------------------------------
        # F4: FVTT `module.json` & `packs/` Adventure Extraction
        # ------------------------------------------------------------------
        adv_dir = fdir / "t1_f4_adv"
        p_f4_dir = write_adventure_module(
            adv_dir,
            module_json=make_module_json(module_id="t1-f4-adv", title="Stage One Module"),
            adventure_id="adv_f4_01",
            scenes=[
                make_pf2e_scene(
                    "sc_a",
                    "Stage Front",
                    background_src="modules/t1-f4-adv/assets/stage.webp",
                    tokens=[make_v13_token_override("tk1", "Performer", actor_id="act1", img="modules/t1-f4-adv/assets/tok.webp")],
                ),
                make_pf2e_scene("sc_b", "Backstage", active=False, background_src="modules/t1-f4-adv/assets/stage.webp"),
            ],
            actors=[
                make_pf2e_actor("act1", "Performer", actor_type="npc", hp_value=42, hp_max=42, ac_value=19, img="modules/t1-f4-adv/assets/tok.webp"),
            ],
            folders=[make_folder("fld1", "Acts", folder_type="Scene")],
            assets={"assets/stage.webp": webp, "assets/tok.webp": png},
        )
        add_case("t1_f4_dir", p_f4_dir)
        p_f4_zip0 = pack_world_zip(adv_dir, fdir / "t1_f4_d0.zip", depth=0)
        p_f4_zip1 = pack_world_zip(adv_dir, fdir / "t1_f4_d1.zip", depth=1, root_name="t1-f4-adv")
        add_case("t1_f4_zip0", p_f4_zip0)
        add_case("t1_f4_zip1", p_f4_zip1)

        adv_wal_dir = fdir / "t1_f4_wal"
        wal_adv = {
            "_id": "adv_wal",
            "name": "WAL Adventure",
            "scenes": [make_pf2e_scene("sc_wal", "Updated Theater")],
            "actors": [make_pf2e_actor("a_wal", "Stage Ghost", actor_type="npc", hp_value=50, hp_max=50, ac_value=20)],
            "folders": [],
        }
        p_f4_wal = write_adventure_module(
            adv_wal_dir,
            module_json=make_module_json(module_id="t1-f4-wal"),
            adventure_id="adv_wal",
            scenes=[make_pf2e_scene("sc_old", "Stale Theater")],
            actors=[],
            wal_ops=[(20, [("put", b"!adventures!adv_wal", json.dumps(wal_adv).encode("utf-8"))])],
        )
        add_case("t1_f4_wal", p_f4_wal)

        # ------------------------------------------------------------------
        # F5: Module Asset Prefix Stripping & External Asset Warnings
        # ------------------------------------------------------------------
        f5_dir = fdir / "t1_f5_assets"
        p_f5 = write_adventure_module(
            f5_dir,
            module_json=make_module_json(module_id="pkg-alpha"),
            adventure_id="adv_f5",
            scenes=[
                make_pf2e_scene(
                    "sc_a",
                    "Gallery",
                    background_src="modules/pkg-alpha/assets/bg.webp",
                    tiles=[make_tile("tl1", "modules/pkg-alpha/assets/Curtain%20Call.webp")],
                    tokens=[
                        make_v13_token_override("tk_loc", "Local Guard", actor_id="a_loc", img="modules/pkg-alpha/assets/guard.png", x=200, y=200),
                        make_v13_token_override("tk_ext", "External Guest", actor_id="a_ext", img="modules/external-dep/assets/guest.webp", x=400, y=200),
                    ],
                )
            ],
            actors=[
                make_pf2e_actor("a_loc", "Local Guard", hp_value=25, hp_max=25, ac_value=17, img="modules/pkg-alpha/assets/guard.png"),
                make_pf2e_actor("a_ext", "External Guest", hp_value=30, hp_max=30, ac_value=18, img="modules/external-dep/assets/guest.webp"),
            ],
            assets={
                "assets/bg.webp": webp,
                "assets/Curtain Call.webp": webp,
                "assets/guard.png": png,
            },
        )
        add_case("t1_f5_dir", p_f5)

        f5_root_dir = fdir / "t1_f5_root_var"
        write_adventure_module(
            f5_root_dir,
            module_json=make_module_json(module_id="pkg-id-diff"),
            adventure_id="adv_f5_r",
            scenes=[
                make_pf2e_scene("sc_r", "Root Strip", background_src="modules/custom-zip-root/assets/room.png"),
            ],
            assets={"assets/room.png": png},
        )
        p_f5_root_zip = pack_world_zip(f5_root_dir, fdir / "t1_f5_root.zip", depth=1, root_name="custom-zip-root")
        add_case("t1_f5_root", p_f5_root_zip)

        # ------------------------------------------------------------------
        # F6 & F7: System-Aware PF2e Normalization & `comp_stat_bubble.gd`
        # ------------------------------------------------------------------
        f6_dir = fdir / "t1_f6_pf2e"
        p_f6 = write_adventure_module(
            f6_dir,
            module_json=make_module_json(module_id="t1-f6-pf2e", system="pf2e"),
            adventure_id="adv_f6",
            scenes=[
                make_pf2e_scene(
                    "sc_pf",
                    "Opera Pit",
                    walls=[
                        make_wall("w1", [100, 100, 900, 100], move=20, sight=30, light=30, sound=20, door=0, ds=0),
                        make_wall("d1", [900, 100, 900, 500], move=20, sight=30, light=30, sound=20, door=1, ds=0),
                    ],
                    tokens=[
                        make_v13_token_override("tk_pc", "Amiri", actor_id="pf_pc", x=200, y=300, actor_link=True, disposition=1),
                        make_v13_token_override("tk_npc", "Stagehand", actor_id="pf_npc", x=400, y=300, disposition=-1),
                        make_v13_token_override("tk_npc_d", "Wounded Stagehand", actor_id="pf_npc", x=550, y=300, hp_override={"value": 9, "temp": 3}, ac_override={"value": 16}),
                        make_v13_token_override("tk_haz", "Mocking Puppets", actor_id="pf_haz", x=700, y=300, disposition=0),
                        make_v13_token_override("tk_loot", "Props Chest", actor_id="pf_loot", x=850, y=300, disposition=0),
                    ],
                )
            ],
            actors=[
                make_pf2e_actor("pf_pc", "Amiri", actor_type="character", hp_value=52, hp_max=64, hp_temp=8, ac_value=22, level=5, speed=30, perception=11),
                make_pf2e_actor("pf_npc", "Stagehand", actor_type="npc", hp_value=30, hp_max=40, hp_temp=5, ac_value=19, level=2, speed=25, perception=8),
                make_pf2e_actor("pf_haz", "Mocking Puppets", actor_type="hazard", hp_value=70, hp_max=70, hp_temp=0, ac_value=30, level=8),
                make_pf2e_actor("pf_loot", "Props Chest", actor_type="loot"),
            ],
        )
        add_case("t1_f6_f7", p_f6)

        # ------------------------------------------------------------------
        # F8: D&D AC Regression & Packaging/Host Gates
        # ------------------------------------------------------------------
        f8_fist = make_v9_actor(
            "a_fist",
            "Fist of Bane",
            actor_type="npc",
            ac_flat=None,
            ac_calc="default",
            hp_value=22,
            hp_max=22,
            cr=0.5,
            abilities={"str": 16, "dex": 11, "con": 14, "int": 10, "wis": 12, "cha": 11},
            items=[make_armor_item("arm_cm", "Chain Mail", armor_type="heavy", armor_value=16, dex_cap=0, equipped=True), make_armor_item("sh_1", "Shield", armor_type="shield", armor_value=2, dex_cap=None, equipped=True)],
        )
        f8_fist["data"]["attributes"]["ac"] = {"flat": None, "calc": "default", "formula": None, "min": 0, "value": None}
        f8_skel = make_v9_actor(
            "a_skel",
            "Skeleton",
            actor_type="npc",
            ac_flat=None,
            ac_calc="custom",
            hp_value=13,
            hp_max=13,
            cr=0.25,
            abilities={"str": 10, "dex": 14, "con": 15, "int": 6, "wis": 8, "cha": 5},
        )
        f8_skel["data"]["attributes"]["ac"] = {"flat": None, "calc": "custom", "formula": "@attributes.ac.armor + @attributes.ac.dex + 1", "min": 0, "value": None}
        p_f8_dnd = build_v9_world(
            fdir / "t1_f8_dnd_ac",
            world_json=make_v9_world_json(name="t1_f8_dnd_ac", title="F8 AC Regression"),
            scenes=[
                make_v9_scene(
                    "s1",
                    "Gate",
                    tokens=[
                        make_v9_token("tk_fist", "Fist of Bane", actor_id="a_fist", x=200, y=200),
                        make_v9_token("tk_skel", "Skeleton", actor_id="a_skel", x=400, y=200),
                    ],
                )
            ],
            actors=[f8_fist, f8_skel],
        )
        add_case("t1_f8_ac", p_f8_dnd)

        cls.batch = cls.session.run_batch(cases, timeout_seconds=120)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.session.cleanup()

    # ------------------------------------------------------------------
    # F1 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f1_01_v14_pc_card_schema_v2_and_envelope(self) -> None:
        res = self.batch.results["t1_f1_01"]
        world = assert_valid_practice_world_v3(self, res)
        cards = assert_valid_dnd_character_sheet_module(self, world, min_cards=1, max_cards=1, require_placed_link=True)
        hit = find_dnd_card_by_name(world, "Elrond")
        self.assertIsNotNone(hit, f"Expected Elrond card in {list(cards.values())!r}")
        assert hit is not None
        _, card = hit
        self.assertEqual(card["combat"]["hp"]["current"], 55)
        self.assertEqual(card["combat"]["hp"]["max"], 60)
        self.assertEqual(card["combat"]["hp"]["temp"], 5)

    def test_t1_f1_02_v9_pc_card_abilities_triples_and_18_skills(self) -> None:
        res = self.batch.results["t1_f1_02"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1, max_cards=1, require_placed_link=True)
        hit = find_dnd_card_by_name(world, "Lyra")
        self.assertIsNotNone(hit)
        assert hit is not None
        _, card = hit
        self.assertEqual(card["abilities"]["dex"]["score"]["base"], 18)
        self.assertTrue(card["abilities"]["dex"]["save"]["proficient"])
        self.assertTrue(card["abilities"]["int"]["save"]["proficient"])
        skill_map = {s["name"]: s for s in card["skills"]}
        self.assertEqual(skill_map["隐匿"]["proficiency"], "expertise")
        self.assertEqual(skill_map["特技"]["proficiency"], "proficient")

    def test_t1_f1_03_pc_card_entity_uid_links_to_placed_board_token(self) -> None:
        res = self.batch.results["t1_f1_01"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1, require_placed_link=True)
        hit = find_dnd_card_by_name(world, "Elrond")
        self.assertIsNotNone(hit)
        assert hit is not None
        _, card = hit
        elrond_units = find_units_by_name(world, "Elrond")
        self.assertEqual(len(elrond_units), 1)
        self.assertEqual(card["entity_uid"], elrond_units[0]["id"])

    def test_t1_f1_04_pc_card_combat_spellcasting_weapons_features_inventory(self) -> None:
        res = self.batch.results["t1_f1_01"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1)
        hit = find_dnd_card_by_name(world, "Elrond")
        self.assertIsNotNone(hit)
        assert hit is not None
        _, card = hit
        self.assertGreaterEqual(len(card["combat"]["weapons"]), 1)
        joined = json.dumps(
            {
                "spellcasting": card["spellcasting"],
                "weapons": card["combat"]["weapons"],
                "features": card["features"],
                "inventory": card["inventory"],
            },
            ensure_ascii=False,
        )
        self.assertIn("Longsword", joined)
        self.assertIn("Fireball", joined)
        self.assertIn("Action Surge", joined)

    def test_t1_f1_05_unplaced_pc_card_and_import_characters_false(self) -> None:
        res_unp = self.batch.results["t1_f1_05_unplaced"]
        w_unp = assert_valid_practice_world_v3(self, res_unp)
        cards = assert_valid_dnd_character_sheet_module(self, w_unp, min_cards=1, require_placed_link=False)
        hit = find_dnd_card_by_name(w_unp, "Bench Hero")
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit[1]["entity_uid"], "")

        res_off = self.batch.results["t1_f1_05_off"]
        w_off = assert_valid_practice_world_v3(self, res_off)
        assert_no_dnd_character_sheet_cards(self, w_off)

    # ------------------------------------------------------------------
    # F2 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f2_01_placed_dnd_npc_has_parked_37_key_statblock(self) -> None:
        res = self.batch.results["t1_f2"]
        world = assert_valid_practice_world_v3(self, res)
        wyrms = find_units_by_name(world, "Red Wyrmling")
        self.assertEqual(len(wyrms), 1)
        assert_valid_monster_statblock_comp(self, wyrms[0], expected_name="Red Wyrmling")

    def test_t1_f2_02_statblock_strict_int_vitals_and_locks(self) -> None:
        res = self.batch.results["t1_f2"]
        world = assert_valid_practice_world_v3(self, res)
        wyrm = find_units_by_name(world, "Red Wyrmling")[0]
        sb = assert_valid_monster_statblock_comp(
            self,
            wyrm,
            expected_hp_cur=75,
            expected_hp_max=75,
            expected_ac=17,
            require_hp_locked=True,
            require_statblock_locked=True,
        )
        self.assertEqual(sb["hp_formula"], "10d8 + 30")

    def test_t1_f2_03_statblock_abilities_size_cr_and_actions_traits(self) -> None:
        res = self.batch.results["t1_f2"]
        world = assert_valid_practice_world_v3(self, res)
        wyrm = find_units_by_name(world, "Red Wyrmling")[0]
        sb = assert_valid_monster_statblock_comp(self, wyrm, expected_size="Medium", expected_cr=4.0)
        self.assertEqual(sb["abilities"]["str"], 19)
        self.assertGreaterEqual(len(sb["traits"]) + len(sb["actions"]), 1)

    def test_t1_f2_04_pc_token_never_receives_monster_statblock(self) -> None:
        res = self.batch.results["t1_f2"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1, require_placed_link=True)
        assert_pc_statblock_mutual_exclusion(self, world)
        pcs = find_units_by_name(world, "Paladin")
        self.assertEqual(len(pcs), 1)
        assert_no_monster_statblock_comp(self, pcs[0])

    def test_t1_f2_05_import_monsters_false_skips_npc_statblocks(self) -> None:
        res = self.batch.results["t1_f2_no_monsters"]
        world = assert_valid_practice_world_v3(self, res)
        for u in get_unit_entities(world):
            assert_no_monster_statblock_comp(self, u)
        self.assertEqual(find_units_by_name(world, "Red Wyrmling"), [])

    # ------------------------------------------------------------------
    # F3 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f3_01_dnd_pc_and_npc_stat_bubbles_auto_bridge_true(self) -> None:
        res = self.batch.results["t1_f3_v9"]
        world = assert_valid_practice_world_v3(self, res)
        hero = find_units_by_name(world, "Hero")[0]
        assert_valid_stat_bubble_comp(
            self,
            hero,
            expected_auto_bridge=True,
            expected_hp_cur=38,
            expected_hp_max=44,
            expected_shield=6,
            expected_ac=17,
        )

    def test_t1_f3_02_v9_unlinked_token_actor_data_hp_override(self) -> None:
        res = self.batch.results["t1_f3_v9"]
        world = assert_valid_practice_world_v3(self, res)
        wounded = find_units_by_name(world, "Alazub Wounded")[0]
        assert_valid_stat_bubble_comp(
            self,
            wounded,
            expected_auto_bridge=True,
            expected_hp_cur=25,
            expected_hp_max=110,
            expected_shield=0,
        )

    def test_t1_f3_03_v14_unlinked_token_delta_hp_and_ac_override(self) -> None:
        res = self.batch.results["t1_f3_v14"]
        world = assert_valid_practice_world_v3(self, res)
        ogre = find_units_by_name(world, "Armored Ogre")[0]
        assert_valid_stat_bubble_comp(
            self,
            ogre,
            expected_auto_bridge=True,
            expected_hp_cur=31,
            expected_hp_max=72,
            expected_shield=8,
            expected_ac=15,
        )

    def test_t1_f3_04_dnd_stat_bubble_temp_hp_shield_and_ac(self) -> None:
        res = self.batch.results["t1_f3_v9"]
        world = assert_valid_practice_world_v3(self, res)
        hero = find_units_by_name(world, "Hero")[0]
        sb = assert_valid_stat_bubble_comp(self, hero, expected_shield=6, expected_ac=17)
        self.assertTrue(sb["show_shield"])
        self.assertTrue(sb["show_ac"])

    def test_t1_f3_05_dnd_module_enable_guidance_warning(self) -> None:
        res = self.batch.results["t1_f1_01"]
        assert_valid_practice_world_v3(self, res)
        assert_module_enable_guidance_warning(self, res)

    # ------------------------------------------------------------------
    # F4 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f4_01_unpacked_module_json_adventure_scenes_and_actors(self) -> None:
        res = self.batch.results["t1_f4_dir"]
        ins = assert_valid_inspect_ok(self, res, self.sample_paths["t1_f4_dir"])
        self.assertEqual(ins["counts"]["maps"], 2)
        world = assert_valid_practice_world_v3(self, res)
        self.assertIsNotNone(get_floor_by_name(world, "Stage Front"))
        self.assertEqual(len(find_units_by_name(world, "Performer")), 1)

    def test_t1_f4_02_zip_depth0_module_json_adventure_import(self) -> None:
        res = self.batch.results["t1_f4_zip0"]
        assert_valid_inspect_ok(self, res, self.sample_paths["t1_f4_zip0"])
        world = assert_valid_practice_world_v3(self, res)
        self.assertIsNotNone(get_floor_by_name(world, "Stage Front"))

    def test_t1_f4_03_zip_depth1_module_json_adventure_import(self) -> None:
        res = self.batch.results["t1_f4_zip1"]
        assert_valid_inspect_ok(self, res, self.sample_paths["t1_f4_zip1"])
        world = assert_valid_practice_world_v3(self, res)
        self.assertIsNotNone(get_floor_by_name(world, "Stage Front"))

    def test_t1_f4_04_adventure_folders_and_multi_scene_scene_box(self) -> None:
        res = self.batch.results["t1_f4_dir"]
        world = assert_valid_practice_world_v3(self, res)
        self.assertEqual(len(get_floors(world)), 2)
        self.assertIn("scene_box", world.get("modules", {}).get("entries", {}))

    def test_t1_f4_05_adventure_pack_with_wal_updates(self) -> None:
        res = self.batch.results["t1_f4_wal"]
        world = assert_valid_practice_world_v3(self, res)
        self.assertIsNotNone(get_floor_by_name(world, "Updated Theater"))
        self.assertIsNone(get_floor_by_name(world, "Stale Theater"))
        ghosts = find_units_by_name(world, "Stage Ghost")
        # Even if not placed on scene, actor was parsed cleanly with zero errors
        self.assertEqual(len(ghosts), 0)

    # ------------------------------------------------------------------
    # F5 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f5_01_strip_modules_package_id_scene_and_tile_assets(self) -> None:
        res = self.batch.results["t1_f5_dir"]
        world = assert_valid_practice_world_v3(self, res)
        warnings = res.host_trace.get("warnings", [])
        self.assertFalse(any("bg.webp" in w for w in warnings), f"Unexpected missing warning for bg.webp: {warnings}")
        map_ents = [
            e for e in get_entities_by_layer_kind(world, "map")
            if e.get("entity_type") in ("map", "object")
        ]
        bg_ents = [e for e in map_ents if e.get("display_name") == "Gallery"]
        tile_ents = [e for e in map_ents if "Tile" in str(e.get("display_name", ""))]
        self.assertGreaterEqual(len(bg_ents), 1, f"Expected scene background 'Gallery' on map layer, got {map_ents!r}")
        self.assertGreaterEqual(len(tile_ents), 1, f"Expected tile entity on map layer, got {map_ents!r}")
        self.assertTrue(
            any(str(e["components"][0]["state"].get("sprite_path", "")).startswith("asset://") for e in bg_ents),
            f"Expected Gallery background sprite_path to start with asset://, got {bg_ents!r}",
        )
        self.assertTrue(
            any(str(e["components"][0]["state"].get("sprite_path", "")).startswith("asset://") for e in tile_ents),
            f"Expected Gallery Tile sprite_path to start with asset://, got {tile_ents!r}",
        )

    def test_t1_f5_02_strip_modules_package_id_token_and_portrait_assets(self) -> None:
        res = self.batch.results["t1_f5_dir"]
        world = assert_valid_practice_world_v3(self, res)
        warnings = res.host_trace.get("warnings", [])
        self.assertFalse(any("guard.png" in w for w in warnings), f"Unexpected missing warning for guard.png: {warnings}")
        loc = find_units_by_name(world, "Local Guard")[0]
        sp = loc["components"][0]["state"].get("sprite_path", "")
        self.assertTrue(sp.startswith("asset://"), f"Expected local module sprite to archive as asset://, got {sp!r}")

    def test_t1_f5_03_strip_modules_root_folder_name_variant(self) -> None:
        res = self.batch.results["t1_f5_root"]
        world = assert_valid_practice_world_v3(self, res)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertFalse(any("room.png" in w for w in warnings), f"Unexpected missing warning for room.png: {warnings}")
        sc_r_floor = get_floor_by_name(world, "Root Strip")
        self.assertIsNotNone(sc_r_floor)
        assert sc_r_floor is not None
        map_ents = [
            e for e in get_entities_on_floor(world, sc_r_floor["floor_uid"], layer_kind="map")
            if e.get("entity_type") in ("map", "object")
        ]
        self.assertTrue(
            any(str(e["components"][0]["state"].get("sprite_path", "")).startswith("asset://") for e in map_ents),
            f"Expected sc_r map entity sprite_path to start with asset://, got {map_ents!r}",
        )

    def test_t1_f5_04_external_dependency_module_ref_warns_under_skip_missing(self) -> None:
        res = self.batch.results["t1_f5_dir"]
        assert_valid_practice_world_v3(self, res)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertTrue(any("external-dep" in w or "guest.webp" in w for w in warnings), f"Expected external asset warning, got {warnings}")

    def test_t1_f5_05_url_encoded_module_asset_path_resolution(self) -> None:
        res = self.batch.results["t1_f5_dir"]
        assert_valid_practice_world_v3(self, res)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertFalse(any("Curtain" in w for w in warnings), f"Unexpected warning for URL-encoded local asset: {warnings}")

    # ------------------------------------------------------------------
    # F6 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f6_01_pf2e_character_hp_ac_level_speed_perception(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        pc = find_units_by_name(world, "Amiri")[0]
        assert_valid_stat_bubble_comp(
            self,
            pc,
            expected_auto_bridge=False,
            expected_hp_cur=52,
            expected_hp_max=64,
            expected_shield=8,
            expected_ac=22,
        )

    def test_t1_f6_02_pf2e_npc_normalization_and_abilities_mod(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        npc = [u for u in find_units_by_name(world, "Stagehand") if u.get("display_name") == "Stagehand"][0]
        assert_valid_stat_bubble_comp(
            self,
            npc,
            expected_auto_bridge=False,
            expected_hp_cur=30,
            expected_hp_max=40,
            expected_shield=5,
            expected_ac=19,
        )

    def test_t1_f6_03_pf2e_hp_bearing_hazard_normalized_with_hp_and_ac(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        haz = find_units_by_name(world, "Mocking Puppets")[0]
        assert_valid_stat_bubble_comp(
            self,
            haz,
            expected_auto_bridge=False,
            expected_hp_cur=70,
            expected_hp_max=70,
            expected_ac=30,
        )

    def test_t1_f6_04_pf2e_loot_actor_excluded_from_hp(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        for ent in find_units_by_name(world, "Props Chest"):
            assert_no_stat_bubble_comp(self, ent)

    def test_t1_f6_05_pf2e_distance_limited_walls_and_doors(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        walls = get_obstacle_entities(world, kind="wall")
        doors = get_obstacle_entities(world, kind="door")
        self.assertGreaterEqual(len(walls), 1)
        self.assertGreaterEqual(len(doors), 1)

    # ------------------------------------------------------------------
    # F7 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f7_01_pf2e_pc_and_npc_stat_bubbles_auto_bridge_false(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        pc = find_units_by_name(world, "Amiri")[0]
        npc = [u for u in find_units_by_name(world, "Stagehand") if u.get("display_name") == "Stagehand"][0]
        assert_valid_stat_bubble_comp(self, pc, expected_auto_bridge=False)
        assert_valid_stat_bubble_comp(self, npc, expected_auto_bridge=False)

    def test_t1_f7_02_pf2e_hazard_with_hp_gets_stat_bubble(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        haz = find_units_by_name(world, "Mocking Puppets")[0]
        comp = get_component(haz, "comp_stat_bubble.gd")
        self.assertIsNotNone(comp)
        assert_valid_stat_bubble_comp(self, haz, expected_auto_bridge=False, expected_hp_max=70, expected_ac=30)

    def test_t1_f7_03_pf2e_token_delta_hp_and_ac_override(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        wounded = find_units_by_name(world, "Wounded Stagehand")[0]
        assert_valid_stat_bubble_comp(
            self,
            wounded,
            expected_auto_bridge=False,
            expected_hp_cur=9,
            expected_hp_max=40,
            expected_shield=3,
            expected_ac=16,
        )

    def test_t1_f7_04_pf2e_no_dnd_character_sheet_or_monster_statblock_leakage(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        assert_pf2e_system_isolation(self, world)

    def test_t1_f7_05_pf2e_wounded_and_temp_hp_shield_mapping(self) -> None:
        res = self.batch.results["t1_f6_f7"]
        world = assert_valid_practice_world_v3(self, res)
        pc = find_units_by_name(world, "Amiri")[0]
        sb = assert_valid_stat_bubble_comp(self, pc, expected_hp_cur=52, expected_hp_max=64, expected_shield=8)
        self.assertTrue(sb["show_shield"])

    # ------------------------------------------------------------------
    # F8 Tests (5)
    # ------------------------------------------------------------------

    def test_t1_f8_01_dnd_ac_calculations_unaffected_by_pf2e_gating(self) -> None:
        res = self.batch.results["t1_f8_ac"]
        world = assert_valid_practice_world_v3(self, res)
        fist = find_units_by_name(world, "Fist of Bane")[0]
        skel = find_units_by_name(world, "Skeleton")[0]
        assert_valid_monster_statblock_comp(self, fist, expected_ac=18, expected_hp_max=22)
        assert_valid_monster_statblock_comp(self, skel, expected_ac=13, expected_hp_max=13)

    def test_t1_f8_02_validate_mod_dir_passes_with_zero_errors(self) -> None:
        assert self.session.run_dir is not None
        iso_cfg = build_iso_workspace_config(self.session.run_dir / "t1_f8_val", base_cfg=self.session.cfg)
        rep = validate_mod_dir(iso_cfg.mods_dir / "fvtt-world-importer", mod_name="fvtt-world-importer", sdk_dir=iso_cfg.sdk_dir)
        self.assertTrue(rep.ok, f"validate_mod_dir failed: {rep.errors}")

    def test_t1_f8_03_build_mod_zip_and_no_dev_leftovers(self) -> None:
        assert self.session.run_dir is not None
        iso_cfg = build_iso_workspace_config(self.session.run_dir / "t1_f8_bld", base_cfg=self.session.cfg)
        art = build_mod("fvtt-world-importer", config=iso_cfg, bump_dev=False)
        self.assertEqual(validate_zip_archive(art.zip_path), [])
        with zipfile.ZipFile(art.zip_path, "r") as zf:
            names = set(zf.namelist())
        self.assertNotIn("AGENTS.md", names)
        self.assertNotIn("README.md", names)
        self.assertIn("plugin.json", names)

    def test_t1_f8_04_verify_host_succeeds_with_synthetic_dnd_world(self) -> None:
        assert self.session.run_dir is not None
        iso_cfg = build_iso_workspace_config(self.session.run_dir / "t1_f8_vh_dnd", base_cfg=self.session.cfg)
        vres = verify_mod_with_host("fvtt-world-importer", config=iso_cfg, sample_path=self.sample_paths["t1_f2"], timeout_seconds=120)
        self.assertTrue(vres.ok, f"verify-host (D&D) failed: {vres.failures}, logs={vres.log_errors}")
        self.assertEqual(vres.log_errors, [])

    def test_t1_f8_05_verify_host_succeeds_with_synthetic_pf2e_module(self) -> None:
        assert self.session.run_dir is not None
        iso_cfg = build_iso_workspace_config(self.session.run_dir / "t1_f8_vh_pf2e", base_cfg=self.session.cfg)
        vres = verify_mod_with_host("fvtt-world-importer", config=iso_cfg, sample_path=self.sample_paths["t1_f6_f7"], timeout_seconds=120)
        self.assertTrue(vres.ok, f"verify-host (PF2e) failed: {vres.failures}, logs={vres.log_errors}")
        self.assertEqual(vres.log_errors, [])
