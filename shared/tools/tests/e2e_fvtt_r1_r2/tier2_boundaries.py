"""Tier 2: Boundary, Negative, Clamping & Corner-Case Tests (F1..F8, 40 tests)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import unittest

from e2e_fvtt_importer.assertions import (
    assert_valid_inspect_fail,
    assert_valid_prepare_fail,
    find_actor_records,
    get_component,
    get_entities,
    get_entities_by_layer_kind,
    get_entities_on_floor,
    get_floor_by_name,
    get_unit_entities,
)
from e2e_fvtt_importer.harness import (
    BatchExecutionSummary,
    ProbeCaseSpec,
    ProbeSession,
    WORKSPACE_ROOT,
)
from fuvtt_devtools.validator import validate_mod_dir

from . import DEFAULT_OPTIONS
from .assertions import (
    assert_case_clean,
    assert_no_dnd_character_sheet_cards,
    assert_no_stat_bubble_comp,
    assert_valid_dnd_character_sheet_module,
    assert_valid_inspect_ok,
    assert_valid_monster_statblock_comp,
    assert_valid_practice_world_v3,
    assert_valid_stat_bubble_comp,
    assert_world_byte_budgets,
    find_dnd_card_by_name,
    find_units_by_name,
    get_dnd_cards,
)
from .fixtures import (
    build_v14_world,
    build_v9_world,
    create_isolated_probe_session,
    make_armor_item,
    make_dnd_class_item,
    make_dnd_feat_item,
    make_dnd_spell_item,
    make_dnd_v14_character,
    make_dnd_v14_npc,
    make_dnd_v9_npc,
    make_dnd_weapon_item,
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
    make_webp_bytes,
    pack_world_zip,
    write_adventure_module,
    write_json_file,
    write_leveldb_collection,
)


class Tier2R1R2BoundaryTests(unittest.TestCase):
    """Tier 2 boundary & negative tests across F1..F8 (`>= 5` tests per feature)."""

    session: ProbeSession
    batch: BatchExecutionSummary
    sample_paths: dict[str, Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = create_isolated_probe_session("r1r2_t2")
        cls.session.setup(require_godot=True)
        assert cls.session.fixture_dir is not None
        fdir = cls.session.fixture_dir
        cls.sample_paths = {}
        cases: list[ProbeCaseSpec] = []

        png = make_png_bytes(2, 2)
        webp = make_webp_bytes()

        def add_case(
            cid: str,
            sample: Path,
            opts: dict[str, object] | None = None,
            *,
            run_inspect: bool = True,
            run_prepare: bool = True,
        ) -> None:
            cls.sample_paths[cid] = sample
            cases.append(
                ProbeCaseSpec(
                    cid,
                    sample.as_posix(),
                    dict(opts or DEFAULT_OPTIONS),
                    run_inspect=run_inspect,
                    run_prepare=run_prepare,
                )
            )

        # --- F1 boundaries ---
        pcs_66 = [
            make_dnd_v14_character(f"pc_{i:02d}", f"Hero {i:02d}", level=3, hp_value=24, hp_max=24)
            for i in range(66)
        ]
        add_case(
            "t2_f1_66pcs",
            build_v14_world(
                fdir / "t2_f1_66pcs",
                world_json=make_v14_world_json(world_id="t2_f1_66", title="66 PCs"),
                scenes=[make_v9_scene("s1", "Hall")],
                actors=pcs_66,
            ),
        )

        huge_lore = "Long lore paragraph. " * 2600  # ~54 KB
        huge_pc = make_dnd_v14_character(
            "pc_huge",
            "Verbose Archmage",
            biography=huge_lore,
            items=[
                make_dnd_spell_item(f"sp_{i}", f"Verbose Spell {i}", level=1, description=huge_lore)
                for i in range(4)
            ],
        )
        add_case(
            "t2_f1_huge",
            build_v14_world(
                fdir / "t2_f1_huge",
                world_json=make_v14_world_json(world_id="t2_f1_huge", title="Huge PC"),
                scenes=[make_v9_scene("s1", "Study", tokens=[make_v9_token("tk_h", "Verbose Archmage", actor_id="pc_huge", disposition=1)])],
                actors=[huge_pc],
            ),
        )

        long_name_pc = make_dnd_v14_character("pc_long", ("A" * 80) + "\n\t", level=2, hp_value=18, hp_max=18)
        add_case(
            "t2_f1_longname",
            build_v14_world(
                fdir / "t2_f1_longname",
                world_json=make_v14_world_json(world_id="t2_f1_ln", title="Long Name PC"),
                scenes=[make_v9_scene("s1", "Gate")],
                actors=[long_name_pc],
            ),
        )

        bad_hp_pc = make_dnd_v14_character(
            "pc_badhp",
            "Battered Squire",
            hp_value=-5,
            hp_max=0,
            items=[make_dnd_class_item("cls_bad", "Commoner", levels=1, hit_dice="d3")],
        )
        add_case(
            "t2_f1_badhp",
            build_v14_world(
                fdir / "t2_f1_badhp",
                world_json=make_v14_world_json(world_id="t2_f1_bh", title="Bad HP PC"),
                scenes=[make_v9_scene("s1", "Camp")],
                actors=[bad_hp_pc],
            ),
        )

        cjk_pc = make_dnd_v14_character(
            "pc_cjk",
            "艾琳娜·星咏",
            level=6,
            hp_value=40,
            hp_max=40,
            items=[
                make_dnd_weapon_item("w_cjk", "星辰长剑", description="银白附魔长剑"),
                make_dnd_spell_item("s_cjk", "月华术", level=2, description="照亮黑暗"),
                make_dnd_feat_item("f_cjk", "精准打击", description="额外伤害"),
            ],
        )
        add_case(
            "t2_f1_cjk",
            build_v14_world(
                fdir / "t2_f1_cjk",
                world_json=make_v14_world_json(world_id="t2_f1_cjk", title="CJK PC"),
                scenes=[make_v9_scene("s1", "月神殿", tokens=[make_v9_token("tk_cjk", "艾琳娜·星咏", actor_id="pc_cjk", disposition=1)])],
                actors=[cjk_pc],
            ),
        )

        # --- F2 boundaries ---
        many_traits = [make_dnd_feat_item(f"tr_{i}", f"Trait {i}", description="Passive trait") for i in range(40)]
        many_actions = [make_dnd_weapon_item(f"ac_{i}", f"Claw {i}", description="Attack") for i in range(40)]
        swarm_npc = make_dnd_v14_npc("npc_swarm", "Hydra Aspect", cr=12.0, size="huge", hp_value=180, hp_max=180, items=many_traits + many_actions)
        add_case(
            "t2_f2_40traits",
            build_v14_world(
                fdir / "t2_f2_40traits",
                world_json=make_v14_world_json(world_id="t2_f2_40", title="40 Traits"),
                scenes=[make_v9_scene("s1", "Pit", tokens=[make_v9_token("tk_sw", "Hydra Aspect", actor_id="npc_swarm")])],
                actors=[swarm_npc],
            ),
        )

        zero_hp_npc = make_dnd_v14_npc("npc_zero", "Fragile Wisp", hp_value=0, hp_max=0, ac_flat=12, cr=0.125)
        add_case(
            "t2_f2_zerohp",
            build_v14_world(
                fdir / "t2_f2_zerohp",
                world_json=make_v14_world_json(world_id="t2_f2_0", title="Zero HP NPC"),
                scenes=[make_v9_scene("s1", "Bog", tokens=[make_v9_token("tk_z", "Fragile Wisp", actor_id="npc_zero")])],
                actors=[zero_hp_npc],
            ),
        )

        size_actors = [
            make_dnd_v14_npc("sz_t", "Pixie", size="tiny", hp_value=2, hp_max=2),
            make_dnd_v14_npc("sz_s", "Goblin", size="sm", hp_value=7, hp_max=7),
            make_dnd_v14_npc("sz_m", "Guard", size="med", hp_value=11, hp_max=11),
            make_dnd_v14_npc("sz_l", "Troll", size="lg", hp_value=84, hp_max=84),
            make_dnd_v14_npc("sz_h", "Roc", size="huge", hp_value=248, hp_max=248),
            make_dnd_v14_npc("sz_g", "Tarrasque", size="grg", hp_value=676, hp_max=676),
            make_dnd_v14_npc("sz_u", "Mystery", size="unknown_sz", hp_value=10, hp_max=10),
        ]
        size_tokens = [
            make_v9_token(f"tk_{a['_id']}", a["name"], actor_id=a["_id"], x=150 + idx * 150, y=200)
            for idx, a in enumerate(size_actors)
        ]
        add_case(
            "t2_f2_sizes",
            build_v14_world(
                fdir / "t2_f2_sizes",
                world_json=make_v14_world_json(world_id="t2_f2_sz", title="All Sizes"),
                scenes=[make_v9_scene("s1", "Menagerie", tokens=size_tokens)],
                actors=size_actors,
            ),
        )

        add_case(
            "t2_f2_dangling",
            build_v14_world(
                fdir / "t2_f2_dangling",
                world_json=make_v14_world_json(world_id="t2_f2_dg", title="Dangling NPC"),
                scenes=[make_v9_scene("s1", "Ruins", tokens=[make_v9_token("tk_dg", "Ghost Ref", actor_id="nonexistent_actor_id")])],
                actors=[],
            ),
        )

        # --- F3 boundaries ---
        traveler = make_dnd_v9_npc("a_trav", "Traveler", hp_value=13, hp_max=13, ac_flat=11)
        corpse_src = make_dnd_v9_npc("a_corp", "Guard", hp_value=18, hp_max=18, ac_flat=14)
        extreme_npc = make_dnd_v9_npc("a_ext", "Titan", hp_value=150000, hp_max=150000, hp_temp=20000, ac_flat=150)
        dummy_0hp = make_dnd_v9_npc("a_0hp", "Crate", hp_value=0, hp_max=0, ac_flat=10)
        add_case(
            "t2_f3_v9_edges",
            build_v9_world(
                fdir / "t2_f3_v9_edges",
                world_json=make_v9_world_json(name="t2_f3_v9_edges", title="F3 V9 Edges"),
                scenes=[
                    make_v9_scene(
                        "s1",
                        "Road",
                        tokens=[
                            make_v9_token_override("tk_dead", "Dead Traveler", actor_id="a_trav", x=200, y=200, hp_override={"value": 0, "temp": 0}),
                            make_v9_token_override("tk_null", "Null Temp Guard", actor_id="a_corp", x=350, y=200, hp_override={"temp": None}),
                            make_v9_token("tk_big", "Titan", actor_id="a_ext", x=500, y=200),
                            make_v9_token("tk_crate", "Crate", actor_id="a_0hp", x=650, y=200),
                        ],
                    )
                ],
                actors=[traveler, corpse_src, extreme_npc, dummy_0hp],
            ),
        )

        v14_base = make_dnd_v14_npc("a_v14b", "Ogre", hp_value=45, hp_max=45, ac_flat=12)
        add_case(
            "t2_f3_v14_sparse",
            build_v14_world(
                fdir / "t2_f3_v14_sparse",
                world_json=make_v14_world_json(world_id="t2_f3_v14s", title="F3 V14 Sparse"),
                scenes=[make_v9_scene("s1", "Cave", tokens=[make_v13_token_override("tk_sp", "Hurt Ogre", actor_id="a_v14b", hp_override={"value": 12})])],
                actors=[v14_base],
            ),
        )

        # --- F4 boundaries ---
        d2_src = fdir / "t2_f4_d2_src"
        write_adventure_module(d2_src, module_json=make_module_json(module_id="t2-f4-d2"), scenes=[make_pf2e_scene("s1", "Deep")])
        add_case("t2_f4_depth2", pack_world_zip(d2_src, fdir / "t2_f4_depth2.zip", depth=2, root_name="outer/inner"), run_prepare=False)

        nopacks_dir = fdir / "t2_f4_nopacks"
        nopacks_dir.mkdir(parents=True, exist_ok=True)
        add_case(
            "t2_f4_nopacks",
            write_json_file(nopacks_dir / "module.json", make_module_json(module_id="t2-f4-np", packs=[])),
            run_prepare=False,
        )

        multipack_dir = fdir / "t2_f4_multipack"
        add_case(
            "t2_f4_multipack",
            write_adventure_module(
                multipack_dir,
                module_json=make_module_json(
                    module_id="t2-f4-mp",
                    packs=[
                        {"name": "items", "type": "Item", "path": "packs/items"},
                        {"name": "adventures", "type": "Adventure", "path": "packs/adventures"},
                    ],
                ),
                scenes=[
                    make_pf2e_scene(
                        "sc_mp",
                        "Multipack Stage",
                        tokens=[make_v13_token_override("tk_mp", "Actor MP", actor_id="a_mp", x=200, y=200)],
                    )
                ],
                actors=[make_pf2e_actor("a_mp", "Actor MP", hp_value=20, hp_max=20, ac_value=15)],
                extra_packs={
                    "items": [(b"!items!itm01", 1, 1, json.dumps({"_id": "itm01", "name": "Dagger", "type": "weapon"}).encode("utf-8"))],
                },
            ),
        )

        corrupt_dir = fdir / "t2_f4_corrupt"
        corrupt_dir.mkdir(parents=True, exist_ok=True)
        corrupt_mj = corrupt_dir / "module.json"
        corrupt_mj.write_bytes(b'{"id": "broken", "packs": [')
        add_case("t2_f4_corrupt", corrupt_mj, run_prepare=False)

        junk_src = fdir / "t2_f4_junk_src"
        write_adventure_module(
            junk_src,
            module_json=make_module_json(module_id="t2-f4-junk"),
            scenes=[make_pf2e_scene("sc_jk", "Clean Stage")],
        )
        add_case(
            "t2_f4_junk_zip",
            pack_world_zip(junk_src, fdir / "t2_f4_junk.zip", depth=1, root_name="t2-f4-junk", macosx_junk=True, ds_store=True),
        )

        # --- F5 boundaries ---
        f5_ext_dir = fdir / "t2_f5_ext"
        ext_tokens = [
            make_v13_token_override(
                f"tk_ext_{i}",
                f"Guest {i}",
                actor_id="a_ext",
                img="modules/missing-ext/assets/ring.webp" if i % 2 == 0 else "modules/missing-ext/assets/hazard.webp",
                x=150 + i * 40,
                y=200,
            )
            for i in range(13)
        ]
        p_f5_ext = write_adventure_module(
            f5_ext_dir,
            module_json=make_module_json(module_id="t2-f5-ext"),
            scenes=[make_pf2e_scene("sc_e", "Ext Refs", tokens=ext_tokens)],
            actors=[make_pf2e_actor("a_ext", "Guest", hp_value=20, hp_max=20, ac_value=15)],
        )
        add_case("t2_f5_strict_fail", p_f5_ext, {**DEFAULT_OPTIONS, "skip_missing_assets": False}, run_inspect=False)
        add_case("t2_f5_13ext_warn", p_f5_ext, {**DEFAULT_OPTIONS, "skip_missing_assets": True})

        f5_trav_dir = fdir / "t2_f5_trav"
        p_f5_trav = write_adventure_module(
            f5_trav_dir,
            module_json=make_module_json(module_id="t2-f5-trav"),
            scenes=[
                make_pf2e_scene(
                    "sc_tr",
                    "Traversal Guard",
                    background_src="modules/t2-f5-trav/../../secret.png",
                    tiles=[make_tile("tl_bs", "\\modules\\t2-f5-trav\\assets\\tile.png")],
                    tokens=[
                        make_v13_token_override("tk_lead", "Slash Tok", actor_id="a_s", img="/modules/t2-f5-trav/assets/tok.png", x=200, y=200),
                        make_v13_token_override("tk_dup1", "Dup 1", actor_id="a_dup", img="modules/t2-f5-trav/assets/shared.webp", x=300, y=200),
                        make_v13_token_override("tk_dup2", "Dup 2", actor_id="a_dup", img="modules/t2-f5-trav/assets/shared.webp", x=400, y=200),
                    ],
                ),
                make_pf2e_scene("sc_tr2", "Dup Scene", active=False, background_src="modules/t2-f5-trav/assets/shared.webp"),
            ],
            actors=[
                make_pf2e_actor("a_s", "Slash Tok", hp_value=15, hp_max=15, ac_value=14),
                make_pf2e_actor("a_dup", "Dup", hp_value=15, hp_max=15, ac_value=14, img="modules/t2-f5-trav/assets/shared.webp"),
            ],
            assets={
                "assets/tile.png": png,
                "assets/tok.png": make_png_bytes(3, 3),
                "assets/shared.webp": webp,
            },
        )
        add_case("t2_f5_paths", p_f5_trav)

        # --- F6 & F7 boundaries ---
        loot_actors = [make_pf2e_actor(f"loot_{i:02d}", f"Chest {i:02d}", actor_type="loot") for i in range(23)]
        loot_tokens = [
            make_v13_token_override(f"tk_l_{i:02d}", f"Chest {i:02d}", actor_id=f"loot_{i:02d}", x=100 + i * 30, y=500, disposition=0)
            for i in range(23)
        ]
        honor_actor = make_pf2e_actor("a_hg", "Honor Guard", actor_type="npc", hp_value=205, hp_max=185, ac_value=27, level=12)
        thunder_actor = make_pf2e_actor("a_trune", "Thunderclap Rune", actor_type="hazard", hp_value=0, hp_max=0, ac_value=0, level=5)
        furn_actor = make_pf2e_actor("a_furn", "Furnerico", actor_type="npc", hp_value=320, hp_max=320, ac_value=42, level=18)
        null_ac_actor = make_pf2e_actor("a_nullac", "Bare Slime", actor_type="npc", hp_value=30, hp_max=30, ac_value=None, speed=None)
        boss_clamp = make_pf2e_actor("a_bclamp", "Cosmic Overlord", actor_type="npc", hp_value=150000, hp_max=150000, ac_value=120, level=25)
        neg_clamp = make_pf2e_actor("a_nclamp", "Broken Automaton", actor_type="npc", hp_value=-10, hp_max=40, ac_value=15, level=3)
        pc_pf = make_pf2e_actor("a_pf_pc", "Kyra", actor_type="character", hp_value=35, hp_max=35, ac_value=20, level=4)

        p_f6_edges = write_adventure_module(
            fdir / "t2_f6_edges",
            module_json=make_module_json(module_id="t2-f6-edges", system="pf2e"),
            scenes=[
                make_pf2e_scene(
                    "sc_choke",
                    "The Choke Level Two",
                    tokens=[
                        make_v13_token_override("tk_dg", "Desert Giant", actor_id="a_hg", x=200, y=200),
                        make_v13_token_override("tk_tr", "Thunderclap Rune", actor_id="a_trune", x=350, y=200, disposition=0),
                        make_v13_token_override("tk_fu", "Furnerico", actor_id="a_furn", x=500, y=200),
                        make_v13_token_override("tk_na", "Bare Slime", actor_id="a_nullac", x=650, y=200),
                        make_v13_token_override("tk_bc", "Cosmic Overlord", actor_id="a_bclamp", x=800, y=200),
                        make_v13_token_override("tk_nc", "Broken Automaton", actor_id="a_nclamp", x=950, y=200),
                        make_v13_token_override("tk_ky", "Kyra", actor_id="a_pf_pc", x=1100, y=200, actor_link=True, disposition=1),
                        *loot_tokens,
                    ],
                )
            ],
            actors=[honor_actor, thunder_actor, furn_actor, null_ac_actor, boss_clamp, neg_clamp, pc_pf, *loot_actors],
        )
        add_case("t2_f6_edges", p_f6_edges)
        add_case("t2_f7_no_monsters", p_f6_edges, {**DEFAULT_OPTIONS, "import_monsters": False})
        add_case("t2_f7_no_chars", p_f6_edges, {**DEFAULT_OPTIONS, "import_characters": False})

        # --- F8 boundaries ---
        ac_actors = [
            make_v9_actor("ac_flat", "Flat Guard", actor_type="npc", ac_flat=17, ac_calc="flat", hp_value=20, hp_max=20),
            make_v9_actor("ac_nat", "Horned Devil", actor_type="npc", ac_flat=18, ac_calc="natural", hp_value=178, hp_max=178, cr=11),
            make_v9_actor(
                "ac_def",
                "Fist of Bane",
                actor_type="npc",
                ac_flat=None,
                ac_calc="default",
                hp_value=22,
                hp_max=22,
                abilities={"str": 16, "dex": 11, "con": 14, "int": 10, "wis": 12, "cha": 11},
                items=[make_armor_item("cm1", "Chain Mail", armor_type="heavy", armor_value=16, dex_cap=0, equipped=True), make_armor_item("sh1", "Shield", armor_type="shield", armor_value=2, dex_cap=None, equipped=True)],
            ),
            make_v9_actor("ac_cust", "Skeleton", actor_type="npc", ac_flat=None, ac_calc="custom", hp_value=13, hp_max=13, abilities={"str": 10, "dex": 14, "con": 15, "int": 6, "wis": 8, "cha": 5}),
        ]
        ac_actors[3]["data"]["attributes"]["ac"] = {"flat": None, "calc": "custom", "formula": "@attributes.ac.armor + @attributes.ac.dex + 1", "min": 0, "value": None}
        add_case(
            "t2_f8_ac_modes",
            build_v9_world(
                fdir / "t2_f8_ac_modes",
                world_json=make_v9_world_json(name="t2_f8_ac", title="F8 AC Modes"),
                scenes=[
                    make_v9_scene(
                        "s1",
                        "Arena",
                        tokens=[
                            make_v9_token(f"tk_{a['_id']}", a["name"], actor_id=a["_id"], x=150 + idx * 150, y=200)
                            for idx, a in enumerate(ac_actors)
                        ],
                    )
                ],
                actors=ac_actors,
            ),
        )

        many_miss_tokens = [
            make_v9_token(f"tk_m_{i:03d}", f"Miss {i}", actor_id="a_m", img=f"worlds/t2_f8_wcap/missing_{i:03d}.png", x=100 + i * 5, y=200)
            for i in range(120)
        ]
        add_case(
            "t2_f8_warn_cap",
            build_v9_world(
                fdir / "t2_f8_wcap",
                world_json=make_v9_world_json(name="t2_f8_wcap", title="Warn Cap"),
                scenes=[make_v9_scene("s1", "Warn Room", tokens=many_miss_tokens)],
                actors=[make_v9_actor("a_m", "Miss", actor_type="npc", hp_value=10, hp_max=10)],
            ),
        )

        add_case(
            "t2_f8_nopcs",
            build_v14_world(
                fdir / "t2_f8_nopcs",
                world_json=make_v14_world_json(world_id="t2_f8_nopcs", title="No PCs"),
                scenes=[make_v9_scene("s1", "Empty", tokens=[make_v9_token("tk_lg", "Lone Goblin", actor_id="npc_only", x=200, y=200)])],
                actors=[make_dnd_v14_npc("npc_only", "Lone Goblin", hp_value=7, hp_max=7, ac_flat=15)],
            ),
        )

        cls.batch = cls.session.run_batch(cases, timeout_seconds=180)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.session.cleanup()

    # --- F1 (5) ---
    def test_t2_f1_01_more_than_64_dnd_pcs_capped_at_64_cards(self) -> None:
        res = self.batch.results["t2_f1_66pcs"]
        world = assert_valid_practice_world_v3(self, res)
        cards = assert_valid_dnd_character_sheet_module(self, world, min_cards=64, max_cards=64)
        self.assertEqual(len(cards), 64)

    def test_t2_f1_02_huge_pc_descriptions_compacted_within_35kib_budget(self) -> None:
        res = self.batch.results["t2_f1_huge"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1, check_sync_budget=True)

    def test_t2_f1_03_pc_character_name_over_64_chars_truncated_and_non_empty(self) -> None:
        res = self.batch.results["t2_f1_longname"]
        world = assert_valid_practice_world_v3(self, res)
        cards = assert_valid_dnd_character_sheet_module(self, world, min_cards=1)
        card = next(iter(cards.values()))
        self.assertTrue(1 <= len(card["identity"]["character_name"]) <= 64)

    def test_t2_f1_04_pc_invalid_hit_dice_and_negative_hp_normalized(self) -> None:
        res = self.batch.results["t2_f1_badhp"]
        world = assert_valid_practice_world_v3(self, res)
        cards = assert_valid_dnd_character_sheet_module(self, world, min_cards=1)
        card = next(iter(cards.values()))
        self.assertGreaterEqual(card["combat"]["hp"]["max"], 1)
        self.assertGreaterEqual(card["combat"]["hp"]["current"], 0)

    def test_t2_f1_05_pc_card_pure_string_keys_and_non_ascii_cjk(self) -> None:
        res = self.batch.results["t2_f1_cjk"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_dnd_character_sheet_module(self, world, min_cards=1, require_placed_link=True)
        hit = find_dnd_card_by_name(world, "艾琳娜")
        self.assertIsNotNone(hit)

    # --- F2 (5) ---
    def test_t2_f2_01_npc_with_over_32_traits_and_actions_capped_at_32(self) -> None:
        res = self.batch.results["t2_f2_40traits"]
        world = assert_valid_practice_world_v3(self, res)
        hydra = find_units_by_name(world, "Hydra Aspect")[0]
        sb = assert_valid_monster_statblock_comp(self, hydra, expected_size="Huge")
        self.assertLessEqual(len(sb["traits"]), 32)
        self.assertLessEqual(len(sb["actions"]), 32)

    def test_t2_f2_02_npc_hp_max_zero_or_missing_clamped_or_excluded(self) -> None:
        res = self.batch.results["t2_f2_zerohp"]
        world = assert_valid_practice_world_v3(self, res)
        wisp = find_units_by_name(world, "Fragile Wisp")[0]
        sb_comp = get_component(wisp, "comp_monster_statblock.gd")
        if sb_comp is not None:
            assert_valid_monster_statblock_comp(self, wisp)
        assert_no_stat_bubble_comp(self, wisp)

    def test_t2_f2_03_npc_all_six_size_categories_and_unknown_fallback(self) -> None:
        res = self.batch.results["t2_f2_sizes"]
        world = assert_valid_practice_world_v3(self, res)
        expected = {
            "Pixie": "Tiny",
            "Goblin": "Small",
            "Guard": "Medium",
            "Troll": "Large",
            "Roc": "Huge",
            "Tarrasque": "Gargantuan",
            "Mystery": None,
        }
        for uname, exp_sz in expected.items():
            ent = find_units_by_name(world, uname)[0]
            assert_valid_monster_statblock_comp(self, ent, expected_size=exp_sz)

    def test_t2_f2_04_statblock_parked_true_and_no_manual_key_invariant(self) -> None:
        res = self.batch.results["t2_f2_sizes"]
        world = assert_valid_practice_world_v3(self, res)
        for u in get_unit_entities(world):
            comp = get_component(u, "comp_monster_statblock.gd")
            self.assertIsNotNone(comp)
            assert comp is not None
            self.assertIs(bool(comp.get("parked", False)), False)
            self.assertNotIn("manual", comp)

    def test_t2_f2_05_dangling_npc_token_with_missing_actor_id(self) -> None:
        res = self.batch.results["t2_f2_dangling"]
        world = assert_valid_practice_world_v3(self, res)
        for u in get_unit_entities(world):
            sb = get_component(u, "comp_monster_statblock.gd")
            if sb is not None:
                assert_valid_monster_statblock_comp(self, u)

    # --- F3 (5) ---
    def test_t2_f3_01_v9_sparse_actor_data_dead_token_0_hp_preserves_hp_max(self) -> None:
        res = self.batch.results["t2_f3_v9_edges"]
        world = assert_valid_practice_world_v3(self, res)
        dead = find_units_by_name(world, "Dead Traveler")[0]
        assert_valid_stat_bubble_comp(self, dead, expected_auto_bridge=True, expected_hp_cur=0, expected_hp_max=13, expected_shield=0)

    def test_t2_f3_02_v9_sparse_actor_data_null_temp_ignored_safely(self) -> None:
        res = self.batch.results["t2_f3_v9_edges"]
        world = assert_valid_practice_world_v3(self, res)
        guard = find_units_by_name(world, "Null Temp Guard")[0]
        assert_valid_stat_bubble_comp(self, guard, expected_auto_bridge=True, expected_hp_cur=18, expected_hp_max=18, expected_shield=0)

    def test_t2_f3_03_v14_sparse_delta_hp_value_only_preserves_base_max(self) -> None:
        res = self.batch.results["t2_f3_v14_sparse"]
        world = assert_valid_practice_world_v3(self, res)
        ogre = find_units_by_name(world, "Hurt Ogre")[0]
        assert_valid_stat_bubble_comp(self, ogre, expected_auto_bridge=True, expected_hp_cur=12, expected_hp_max=45)

    def test_t2_f3_04_extreme_hp_and_ac_clamped_to_host_bounds(self) -> None:
        res = self.batch.results["t2_f3_v9_edges"]
        world = assert_valid_practice_world_v3(self, res)
        titan = find_units_by_name(world, "Titan")[0]
        sb = assert_valid_stat_bubble_comp(self, titan, expected_auto_bridge=True)
        self.assertLessEqual(sb["hp_max"], 99999)
        self.assertLessEqual(sb["hp_cur"], 99999)
        self.assertLessEqual(sb["shield"], 9999)
        self.assertLessEqual(sb["ac"], 99)

    def test_t2_f3_05_dnd_actor_with_hp_max_0_excluded_from_stat_bubble(self) -> None:
        res = self.batch.results["t2_f3_v9_edges"]
        world = assert_valid_practice_world_v3(self, res)
        crate = find_units_by_name(world, "Crate")[0]
        assert_no_stat_bubble_comp(self, crate)

    # --- F4 (5) ---
    def test_t2_f4_01_zip_depth2_module_json_fails_cleanly(self) -> None:
        res = self.batch.results["t2_f4_depth2"]
        assert_valid_inspect_fail(self, res)

    def test_t2_f4_02_module_json_without_packs_fails_cleanly(self) -> None:
        res = self.batch.results["t2_f4_nopacks"]
        assert_valid_inspect_fail(self, res)

    def test_t2_f4_03_adventure_with_multiple_packs_and_non_adventure_packs(self) -> None:
        res = self.batch.results["t2_f4_multipack"]
        world = assert_valid_practice_world_v3(self, res)
        self.assertIsNotNone(get_floor_by_name(world, "Multipack Stage"))
        actors_mp = find_units_by_name(world, "Actor MP")
        self.assertEqual(len(actors_mp), 1)
        assert_valid_stat_bubble_comp(
            self,
            actors_mp[0],
            expected_auto_bridge=False,
            expected_hp_cur=20,
            expected_hp_max=20,
            expected_ac=15,
        )
        self.assertEqual(find_actor_records(world, "Dagger"), [])
        self.assertFalse(any("Dagger" in str(e.get("display_name", "")) for e in get_entities(world)))

    def test_t2_f4_04_module_json_corrupt_json_fails_cleanly(self) -> None:
        res = self.batch.results["t2_f4_corrupt"]
        assert_valid_inspect_fail(self, res)

    def test_t2_f4_05_zip_module_json_with_macosx_and_ds_store_junk(self) -> None:
        res = self.batch.results["t2_f4_junk_zip"]
        assert_valid_inspect_ok(self, res, self.sample_paths["t2_f4_junk_zip"])
        world = assert_valid_practice_world_v3(self, res)
        self.assertEqual(len(world["catalog"]["floors"]), 1)

    # --- F5 (5) ---
    def test_t2_f5_01_external_module_refs_strict_mode_fails_cleanly(self) -> None:
        res = self.batch.results["t2_f5_strict_fail"]
        assert_valid_prepare_fail(self, res)

    def test_t2_f5_02_13_external_module_refs_emits_bounded_warnings(self) -> None:
        res = self.batch.results["t2_f5_13ext_warn"]
        assert_valid_practice_world_v3(self, res)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertTrue(any("missing-ext" in w or "ring.webp" in w for w in warnings))
        self.assertLessEqual(len(warnings), 100)
        self.assertLessEqual(len("\n".join(warnings)), 7000)

    def test_t2_f5_03_path_traversal_in_modules_asset_ref_blocked(self) -> None:
        res = self.batch.results["t2_f5_paths"]
        assert_valid_practice_world_v3(self, res)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertTrue(any("secret.png" in w or ".." in w for w in warnings))

    def test_t2_f5_04_backslashes_and_leading_slash_in_modules_ref(self) -> None:
        res = self.batch.results["t2_f5_paths"]
        world = assert_valid_practice_world_v3(self, res)
        slash_tok = find_units_by_name(world, "Slash Tok")[0]
        sp = str(slash_tok["components"][0]["state"].get("sprite_path", ""))
        self.assertTrue(sp.startswith("asset://"), f"Expected leading-slash module asset to resolve as asset://, got {sp!r}")

        tile_ents = [
            e for e in get_entities_by_layer_kind(world, "map")
            if e.get("entity_type") in ("map", "object") and "Tile" in str(e.get("display_name", ""))
        ]
        self.assertGreaterEqual(len(tile_ents), 1, f"Expected backslash tile entity on map layer, got {tile_ents!r}")
        self.assertTrue(
            any(str(e["components"][0]["state"].get("sprite_path", "")).startswith("asset://") for e in tile_ents),
            f"Expected backslash tile entity to resolve as asset://, got {tile_ents!r}",
        )
        assert res.prepare_result is not None
        self.assertGreaterEqual(int(res.prepare_result["counts"]["assets"]), 2)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertFalse(any("tok.png" in w for w in warnings), f"Unexpected warning for tok.png: {warnings}")
        self.assertFalse(any("tile.png" in w for w in warnings), f"Unexpected warning for tile.png: {warnings}")

    def test_t2_f5_05_duplicate_asset_refs_across_scenes_and_actors_deduped(self) -> None:
        res = self.batch.results["t2_f5_paths"]
        ins = assert_valid_inspect_ok(self, res, self.sample_paths["t2_f5_paths"])
        self.assertEqual(ins["counts"]["images"], 4)
        self.assertEqual(ins["unique_images"], 4)
        self.assertEqual(ins["counts"]["selected_images"], 3)
        world = assert_valid_practice_world_v3(self, res)
        assert res.prepare_result is not None
        self.assertEqual(int(res.prepare_result["counts"]["assets"]), 3)
        dup1 = find_units_by_name(world, "Dup 1")[0]
        dup2 = find_units_by_name(world, "Dup 2")[0]
        sp1 = str(dup1["components"][0]["state"].get("sprite_path", ""))
        sp2 = str(dup2["components"][0]["state"].get("sprite_path", ""))
        self.assertTrue(sp1.startswith("asset://"), f"Expected Dup 1 asset:// sprite_path, got {sp1!r}")
        self.assertEqual(sp1, sp2)

        dup_scene_floor = get_floor_by_name(world, "Dup Scene")
        self.assertIsNotNone(dup_scene_floor)
        assert dup_scene_floor is not None
        dup_scene_maps = [
            e for e in get_entities_on_floor(world, dup_scene_floor["floor_uid"], layer_kind="map")
            if e.get("entity_type") in ("map", "object")
        ]
        self.assertGreaterEqual(len(dup_scene_maps), 1, f"Expected Dup Scene map entity, got {dup_scene_maps!r}")
        sp_scene = str(dup_scene_maps[0]["components"][0]["state"].get("sprite_path", ""))
        self.assertEqual(sp_scene, sp1)

    # --- F6 (5) ---
    def test_t2_f6_01_pf2e_honor_guard_hp_cur_exceeds_hp_max_205_over_185(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        dg = find_units_by_name(world, "Desert Giant", floor_name="The Choke Level Two")[0]
        assert_valid_stat_bubble_comp(
            self,
            dg,
            expected_auto_bridge=False,
            allowed_hp_cur=(185, 205),
            expected_hp_max=185,
            expected_ac=27,
        )

    def test_t2_f6_02_pf2e_zero_hp_hazard_thunderclap_rune_excluded(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        for ent in find_units_by_name(world, "Thunderclap Rune"):
            assert_no_stat_bubble_comp(self, ent)

    def test_t2_f6_03_pf2e_23_loot_actors_all_excluded_from_hp(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        for ent in get_entities(world):
            if str(ent.get("display_name", "")).startswith("Chest "):
                assert_no_stat_bubble_comp(self, ent)

    def test_t2_f6_04_pf2e_high_level_and_large_hp_320_normalized(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        furn = find_units_by_name(world, "Furnerico")[0]
        assert_valid_stat_bubble_comp(self, furn, expected_auto_bridge=False, expected_hp_cur=320, expected_hp_max=320, expected_ac=42)

    def test_t2_f6_05_pf2e_null_or_missing_ac_and_speed_defaults_safely(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        slime = find_units_by_name(world, "Bare Slime")[0]
        assert_valid_stat_bubble_comp(self, slime, expected_auto_bridge=False, expected_hp_cur=30, expected_hp_max=30, expected_ac=0)

    # --- F7 (5) ---
    def test_t2_f7_01_pf2e_stat_bubble_parked_and_no_manual_key(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        bubbles = 0
        for u in get_unit_entities(world):
            comp = get_component(u, "comp_stat_bubble.gd")
            if comp is not None:
                bubbles += 1
                assert_valid_stat_bubble_comp(self, u, expected_auto_bridge=False)
        self.assertGreaterEqual(bubbles, 5)

    def test_t2_f7_02_pf2e_stat_bubble_hp_exceeding_99999_clamped(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        overlord = find_units_by_name(world, "Cosmic Overlord")[0]
        sb = assert_valid_stat_bubble_comp(self, overlord, expected_auto_bridge=False)
        self.assertLessEqual(sb["hp_max"], 99999)
        self.assertLessEqual(sb["hp_cur"], 99999)

    def test_t2_f7_03_pf2e_stat_bubble_ac_over_99_and_negative_clamped(self) -> None:
        res = self.batch.results["t2_f6_edges"]
        world = assert_valid_practice_world_v3(self, res)
        overlord = find_units_by_name(world, "Cosmic Overlord")[0]
        sb_ov = assert_valid_stat_bubble_comp(self, overlord, expected_auto_bridge=False)
        self.assertLessEqual(sb_ov["ac"], 99)

        auto = find_units_by_name(world, "Broken Automaton")[0]
        sb_au = assert_valid_stat_bubble_comp(self, auto, expected_auto_bridge=False, expected_hp_max=40)
        self.assertGreaterEqual(sb_au["hp_cur"], 0)

    def test_t2_f7_04_pf2e_import_monsters_false_excludes_npcs_keeps_pcs(self) -> None:
        res = self.batch.results["t2_f7_no_monsters"]
        world = assert_valid_practice_world_v3(self, res)
        kyra = find_units_by_name(world, "Kyra")
        self.assertEqual(len(kyra), 1)
        assert_valid_stat_bubble_comp(self, kyra[0], expected_auto_bridge=False)
        self.assertEqual(find_units_by_name(world, "Furnerico"), [])

    def test_t2_f7_05_pf2e_import_characters_false_excludes_pcs_keeps_npcs(self) -> None:
        res = self.batch.results["t2_f7_no_chars"]
        world = assert_valid_practice_world_v3(self, res)
        self.assertEqual(find_units_by_name(world, "Kyra"), [])
        furn = find_units_by_name(world, "Furnerico")
        self.assertEqual(len(furn), 1)
        assert_valid_stat_bubble_comp(self, furn[0], expected_auto_bridge=False)

    # --- F8 (5) ---
    def test_t2_f8_01_world_modules_size_within_probe_and_host_budgets(self) -> None:
        res = self.batch.results["t2_f1_66pcs"]
        assert_valid_practice_world_v3(self, res)
        assert_world_byte_budgets(self, res, probe_mode=True)

    def test_t2_f8_02_dnd_mixed_ac_calc_modes_flat_natural_default_custom(self) -> None:
        res = self.batch.results["t2_f8_ac_modes"]
        world = assert_valid_practice_world_v3(self, res)
        assert_valid_monster_statblock_comp(self, find_units_by_name(world, "Flat Guard")[0], expected_ac=17)
        assert_valid_monster_statblock_comp(self, find_units_by_name(world, "Horned Devil")[0], expected_ac=18)
        assert_valid_monster_statblock_comp(self, find_units_by_name(world, "Fist of Bane")[0], expected_ac=18)
        assert_valid_monster_statblock_comp(self, find_units_by_name(world, "Skeleton")[0], expected_ac=13)

    def test_t2_f8_03_warning_list_never_exceeds_host_cap_100_or_7000_chars(self) -> None:
        res = self.batch.results["t2_f8_warn_cap"]
        assert_valid_practice_world_v3(self, res)
        warnings = [str(w) for w in res.host_trace.get("warnings", [])]
        self.assertGreaterEqual(len(warnings), 1)
        self.assertLessEqual(len(warnings), 100)
        self.assertLessEqual(len("\n".join(warnings)), 7000)

    def test_t2_f8_04_validate_mod_dir_rejects_broken_manifest_in_copy(self) -> None:
        assert self.session.run_dir is not None
        broken_dir = self.session.run_dir / "broken_mod_copy"
        shutil.copytree(WORKSPACE_ROOT / "mods" / "fvtt-world-importer", broken_dir)
        pj = broken_dir / "plugin.json"
        data = json.loads(pj.read_text(encoding="utf-8"))
        data["schema"] = "broken.schema.v999"
        pj.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        rep = validate_mod_dir(broken_dir, mod_name="fvtt-world-importer", sdk_dir=self.session.cfg.sdk_dir)
        self.assertFalse(rep.ok)
        self.assertTrue(len(rep.errors) >= 1)

    def test_t2_f8_05_dnd_empty_world_no_pcs_emits_no_corrupt_sheet_entry(self) -> None:
        res = self.batch.results["t2_f8_nopcs"]
        world = assert_valid_practice_world_v3(self, res)
        assert_no_dnd_character_sheet_cards(self, world)
        goblin = find_units_by_name(world, "Lone Goblin")[0]
        assert_valid_monster_statblock_comp(self, goblin, expected_hp_max=7, expected_ac=15)
