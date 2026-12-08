"""Opaque-box FUS v0.0.65-v0.0.66 host contract validators for R1/R2/R3."""

from __future__ import annotations

import json
import re
from typing import Any, Iterable
import unittest

from e2e_fvtt_importer.assertions import (
    assert_case_clean,
    assert_valid_inspect_ok,
    assert_valid_practice_world_v3,
    get_component,
    get_entities,
    get_floors,
    get_unit_entities,
)
from e2e_fvtt_importer.harness import ProbeCaseResult


_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")

STANDARD_SKILLS: tuple[tuple[str, str], ...] = (
    ("运动", "str"),
    ("特技", "dex"),
    ("巧手", "dex"),
    ("隐匿", "dex"),
    ("调查", "int"),
    ("奥秘", "int"),
    ("历史", "int"),
    ("自然", "int"),
    ("宗教", "int"),
    ("察觉", "wis"),
    ("洞悉", "wis"),
    ("驯兽", "wis"),
    ("医药", "wis"),
    ("求生", "wis"),
    ("游说", "cha"),
    ("欺瞒", "cha"),
    ("威吓", "cha"),
    ("表演", "cha"),
)

STATBLOCK_KEYS: frozenset[str] = frozenset({
    "schema_version",
    "slug",
    "name",
    "name_en",
    "source",
    "token_url",
    "token_fallback_url",
    "size_cat",
    "creature_type",
    "type_detail",
    "alignment",
    "cr",
    "cr_num",
    "ac",
    "ac_note",
    "hp_cur",
    "hp_max",
    "hp_temp",
    "hp_formula",
    "hp_locked",
    "statblock_locked",
    "speed_text",
    "abilities",
    "saves_text",
    "skills_text",
    "vuln_text",
    "resist_text",
    "immune_text",
    "cond_immune_text",
    "senses",
    "languages_text",
    "traits",
    "actions",
    "bonus_actions",
    "reactions",
    "legendary_header",
    "legendary_actions",
})

STAT_BUBBLE_STATE_KEYS: frozenset[str] = frozenset({
    "schema_version",
    "hp_cur",
    "hp_max",
    "shield",
    "ac",
    "show_shield",
    "show_ac",
    "auto_bridge",
    "anchor_pos",
    "locked",
})

ABILITY_KEYS: tuple[str, ...] = ("str", "dex", "con", "int", "wis", "cha")
VALID_SIZE_CATS: frozenset[str] = frozenset({"Tiny", "Small", "Medium", "Large", "Huge", "Gargantuan"})
VALID_VISIBILITIES: frozenset[str] = frozenset({"owners", "public"})
VALID_HIT_DICE: frozenset[int] = frozenset({4, 6, 8, 10, 12})
VALID_ANCHOR_POS: frozenset[str] = frozenset({"top", "bottom"})
VALID_SKILL_PROFICIENCIES: frozenset[str] = frozenset({"none", "proficient", "expertise"})

DND_SHEET_MAX_CARDS = 64
DND_SHEET_MAX_GUESSES = 256
DND_SHEET_SYNC_BUDGET_BYTES = 35 * 1024
DND_SHEET_HARD_MAX_BYTES = 262144

COMP_MONSTER_STATBLOCK_SCRIPT = "res://modules/monster_compendium/comp_monster_statblock.gd"
COMP_STAT_BUBBLE_SCRIPT = "res://modules/stat_bubbles/comp_stat_bubble.gd"


def _is_strict_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def assert_pure_string_keys(tc: unittest.TestCase, val: Any, ctx: str = "") -> None:
    """Verify all dict keys are Python `str` (matching `card_schema.gd` `Values.is_data()` + `_string_keys()`)."""
    if isinstance(val, dict):
        for k, v in val.items():
            tc.assertIsInstance(k, str, f"{ctx} non-string key: {k!r}")
            assert_pure_string_keys(tc, v, f"{ctx}.{k}")
    elif isinstance(val, list):
        for idx, item in enumerate(val):
            assert_pure_string_keys(tc, item, f"{ctx}[{idx}]")


def estimate_card_bytes(card: dict[str, Any]) -> int:
    """Conservative JSON byte estimate (and upper/close proxy for Godot `var_to_bytes`)."""
    return len(json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def get_dnd_character_sheet_entry(world: dict[str, Any]) -> dict[str, Any] | None:
    return world.get("modules", {}).get("entries", {}).get("dnd_character_sheet")


def get_dnd_cards(world: dict[str, Any]) -> dict[str, dict[str, Any]]:
    entry = get_dnd_character_sheet_entry(world)
    if not isinstance(entry, dict):
        return {}
    state = entry.get("state", {})
    if not isinstance(state, dict):
        return {}
    cards = state.get("cards", {})
    return dict(cards) if isinstance(cards, dict) else {}


def find_dnd_card_by_name(world: dict[str, Any], name: str) -> tuple[str, dict[str, Any]] | None:
    target = name.strip().casefold()
    for cid, card in get_dnd_cards(world).items():
        cname = str(card.get("identity", {}).get("character_name", "")).strip().casefold()
        if cname == target or target in cname:
            return cid, card
    return None


def find_units_by_name(
    world: dict[str, Any],
    name: str,
    *,
    floor_name: str | None = None,
    exact: bool = False,
) -> list[dict[str, Any]]:
    if floor_name is not None:
        floor_uids = [
            str(f.get("floor_uid"))
            for f in get_floors(world)
            if f.get("name") == floor_name and f.get("floor_uid")
        ]
        if not floor_uids:
            return []
        units: list[dict[str, Any]] = []
        for fuid in floor_uids:
            units.extend(get_unit_entities(world, floor_uid=fuid))
    else:
        units = get_unit_entities(world)
    target = name.strip().casefold()
    if exact:
        return [u for u in units if str(u.get("display_name", "")).strip().casefold() == target]
    return [u for u in units if target in str(u.get("display_name", "")).strip().casefold()]


def _assert_triple(tc: unittest.TestCase, val: Any, ctx: str) -> None:
    tc.assertIsInstance(val, dict, f"{ctx} triple must be dict, got {val!r}")
    assert isinstance(val, dict)
    tc.assertIn("base", val, f"{ctx} missing 'base'")
    tc.assertTrue(_is_strict_int(val["base"]), f"{ctx}.base must be int, got {val['base']!r}")
    for opt_k in ("auto", "override"):
        tc.assertIn(opt_k, val, f"{ctx} missing {opt_k!r}")
        ov = val[opt_k]
        tc.assertTrue(ov is None or _is_strict_int(ov), f"{ctx}.{opt_k} must be int|None, got {ov!r}")


def assert_valid_dnd_character_sheet_module(
    tc: unittest.TestCase,
    world: dict[str, Any],
    *,
    min_cards: int = 1,
    max_cards: int = DND_SHEET_MAX_CARDS,
    require_placed_link: bool = False,
    check_sync_budget: bool = True,
) -> dict[str, dict[str, Any]]:
    """Validate `world.modules.entries["dnd_character_sheet"]` against FUS v0.0.65-v0.0.66 `card_schema.gd` v2."""
    entry = get_dnd_character_sheet_entry(world)
    tc.assertIsInstance(entry, dict, "Missing world.modules.entries['dnd_character_sheet']")
    assert isinstance(entry, dict)
    tc.assertEqual(entry.get("version"), 1, f"dnd_character_sheet outer version != 1: {entry.get('version')!r}")

    state = entry.get("state")
    tc.assertIsInstance(state, dict, "dnd_character_sheet.state must be dict")
    assert isinstance(state, dict)
    assert_pure_string_keys(tc, state, "dnd_character_sheet.state")

    tc.assertEqual(state.get("schema_version"), 1, f"dnd_character_sheet inner schema_version != 1: {state!r}")
    cards = state.get("cards")
    tc.assertIsInstance(cards, dict, "dnd_character_sheet.cards must be dict")
    assert isinstance(cards, dict)
    tc.assertIsInstance(state.get("primary_by_owner"), dict, "primary_by_owner must be dict")
    guesses = state.get("shared_guesses")
    tc.assertIsInstance(guesses, dict, "shared_guesses must be dict")
    assert isinstance(guesses, dict)
    tc.assertLessEqual(len(guesses), DND_SHEET_MAX_GUESSES)
    for gkey in guesses:
        tc.assertRegex(str(gkey), _HEX32_RE, f"shared_guesses key must be 32-hex: {gkey!r}")

    tc.assertLessEqual(len(cards), DND_SHEET_MAX_CARDS, f"card count exceeds hard limit 64: {len(cards)}")
    tc.assertGreaterEqual(len(cards), min_cards, f"expected >= {min_cards} cards, got {len(cards)}")
    tc.assertLessEqual(len(cards), max_cards, f"expected <= {max_cards} cards, got {len(cards)}")

    unit_ids = {str(u.get("id", "")) for u in get_unit_entities(world)}
    linked_count = 0

    for cid, card in cards.items():
        tc.assertRegex(str(cid), _HEX32_RE, f"card key must be 32 lowercase hex: {cid!r}")
        tc.assertIsInstance(card, dict)
        assert isinstance(card, dict)

        tc.assertEqual(card.get("schema_version"), 2, f"card {cid} schema_version != 2: {card.get('schema_version')!r}")
        tc.assertEqual(card.get("card_id"), cid, f"card {cid} card_id mismatch: {card.get('card_id')!r}")

        owner = str(card.get("owner", ""))
        tc.assertTrue(
            owner == "host" or bool(_HEX32_RE.match(owner)),
            f"card {cid} invalid owner: {owner!r}",
        )
        tc.assertIsInstance(card.get("access"), bool, f"card {cid} access must be bool")
        tc.assertIn(card.get("visibility"), VALID_VISIBILITIES, f"card {cid} invalid visibility: {card.get('visibility')!r}")

        euid = card.get("entity_uid", "")
        tc.assertIsInstance(euid, str)
        assert isinstance(euid, str)
        if euid != "":
            tc.assertRegex(euid, _HEX32_RE, f"card {cid} entity_uid must be '' or 32-hex: {euid!r}")
            tc.assertIn(euid, unit_ids, f"card {cid} entity_uid {euid!r} not found among placed BoardToken units")
            linked_count += 1

        identity = card.get("identity")
        tc.assertIsInstance(identity, dict)
        assert isinstance(identity, dict)
        cname = identity.get("character_name", "")
        tc.assertIsInstance(cname, str)
        tc.assertTrue(1 <= len(cname.strip()) <= 64, f"card {cid} invalid character_name: {cname!r}")

        _assert_triple(tc, card.get("total_level"), f"card[{cid}].total_level")
        _assert_triple(tc, card.get("proficiency_bonus"), f"card[{cid}].proficiency_bonus")

        abilities = card.get("abilities")
        tc.assertIsInstance(abilities, dict)
        assert isinstance(abilities, dict)
        for ab in ABILITY_KEYS:
            tc.assertIn(ab, abilities, f"card {cid} missing ability {ab!r}")
            ab_d = abilities[ab]
            tc.assertIsInstance(ab_d, dict)
            _assert_triple(tc, ab_d.get("score"), f"card[{cid}].abilities.{ab}.score")
            _assert_triple(tc, ab_d.get("modifier"), f"card[{cid}].abilities.{ab}.modifier")
            save = ab_d.get("save")
            tc.assertIsInstance(save, dict)
            tc.assertIsInstance(save.get("proficient"), bool)
            tc.assertTrue(_is_strict_int(save.get("misc")))
            _assert_triple(tc, save.get("bonus"), f"card[{cid}].abilities.{ab}.save.bonus")

        skills = card.get("skills")
        tc.assertIsInstance(skills, list, f"card {cid} skills must be list")
        assert isinstance(skills, list)
        tc.assertEqual(len(skills), 18, f"card {cid} skills count != 18: {len(skills)}")
        observed_pairs = [(s.get("name"), s.get("ability")) for s in skills]
        tc.assertEqual(tuple(observed_pairs), STANDARD_SKILLS, f"card {cid} skills mismatch STANDARD_SKILLS")
        for s_idx, sk in enumerate(skills):
            tc.assertIn(sk.get("proficiency"), VALID_SKILL_PROFICIENCIES, f"card {cid} skill[{s_idx}] proficiency invalid")
            tc.assertTrue(_is_strict_int(sk.get("misc_bonus")))
            _assert_triple(tc, sk.get("total"), f"card[{cid}].skills[{s_idx}].total")

        combat = card.get("combat")
        tc.assertIsInstance(combat, dict)
        assert isinstance(combat, dict)
        _assert_triple(tc, combat.get("ac"), f"card[{cid}].combat.ac")
        _assert_triple(tc, combat.get("initiative"), f"card[{cid}].combat.initiative")
        _assert_triple(tc, combat.get("passive_perception"), f"card[{cid}].combat.passive_perception")
        hp = combat.get("hp")
        tc.assertIsInstance(hp, dict)
        assert isinstance(hp, dict)
        tc.assertTrue(_is_strict_int(hp.get("max")) and int(hp["max"]) >= 1, f"card {cid} hp.max invalid: {hp!r}")
        tc.assertTrue(
            _is_strict_int(hp.get("current")) and 0 <= int(hp["current"]) <= int(hp["max"]),
            f"card {cid} hp.current out of 0..max: {hp!r}",
        )
        tc.assertTrue(_is_strict_int(hp.get("temp")) and int(hp["temp"]) >= 0, f"card {cid} hp.temp invalid: {hp!r}")
        tc.assertIsInstance(combat.get("hp_locked"), bool, f"card {cid} combat.hp_locked must be bool")
        hd = combat.get("hit_dice")
        tc.assertIsInstance(hd, dict)
        assert isinstance(hd, dict)
        tc.assertIn(hd.get("die_size"), VALID_HIT_DICE, f"card {cid} hit_dice.die_size invalid: {hd!r}")
        mv = combat.get("movement")
        tc.assertIsInstance(mv, dict)
        for mv_k in ("walk", "fly", "swim", "climb", "burrow"):
            tc.assertIn(mv_k, mv, f"card {cid} combat.movement missing {mv_k!r}")

        for sec_k in ("spellcasting", "features", "inventory"):
            tc.assertIsInstance(card.get(sec_k), dict, f"card {cid} missing dict section {sec_k!r}")
        tc.assertIsInstance(card.get("combat", {}).get("weapons"), list, f"card {cid} combat.weapons must be list")

        json_bytes = estimate_card_bytes(card)
        tc.assertLess(json_bytes, DND_SHEET_HARD_MAX_BYTES, f"card {cid} exceeds 256 KiB hard limit ({json_bytes} B)")
        if check_sync_budget:
            tc.assertLessEqual(
                json_bytes,
                DND_SHEET_SYNC_BUDGET_BYTES,
                f"card {cid} exceeds 35 KiB multiplayer sync budget ({json_bytes} B)",
            )

    if require_placed_link:
        tc.assertGreaterEqual(linked_count, 1, "Expected at least one card with non-empty entity_uid linked to BoardToken")

    return cards


def assert_no_dnd_character_sheet_cards(tc: unittest.TestCase, world: dict[str, Any]) -> None:
    cards = get_dnd_cards(world)
    tc.assertEqual(cards, {}, f"Expected zero dnd_character_sheet cards, got {list(cards.keys())!r}")


def assert_valid_monster_statblock_comp(
    tc: unittest.TestCase,
    entity: dict[str, Any],
    *,
    expected_name: str | None = None,
    expected_hp_cur: int | None = None,
    expected_hp_max: int | None = None,
    expected_hp_temp: int | None = None,
    expected_ac: int | None = None,
    expected_size: str | None = None,
    expected_cr: float | None = None,
    require_hp_locked: bool | None = None,
    require_statblock_locked: bool | None = None,
) -> dict[str, Any]:
    """Validate parked `comp_monster_statblock.gd` component against FUS `monster_schema.gd`."""
    comp = get_component(entity, "comp_monster_statblock.gd")
    tc.assertIsNotNone(comp, f"Entity {entity.get('display_name')!r} missing comp_monster_statblock.gd")
    assert comp is not None
    tc.assertEqual(comp.get("script"), COMP_MONSTER_STATBLOCK_SCRIPT)
    tc.assertIs(bool(comp.get("parked", False)), False, f"comp_monster_statblock on {entity.get('display_name')!r} must have parked=False")
    tc.assertNotIn("manual", comp, f"comp_monster_statblock on {entity.get('display_name')!r} must NOT set 'manual'")

    raw_state = comp.get("state")
    tc.assertIsInstance(raw_state, dict)
    assert isinstance(raw_state, dict)
    state = raw_state.get("statblock", raw_state) if set(raw_state.keys()) == {"statblock"} else raw_state
    tc.assertIsInstance(state, dict)
    assert isinstance(state, dict)
    assert_pure_string_keys(tc, state, f"statblock[{entity.get('display_name')}]")

    tc.assertEqual(set(state.keys()), STATBLOCK_KEYS, f"Statblock keys mismatch on {entity.get('display_name')!r}")
    tc.assertEqual(state.get("schema_version"), 1)
    tc.assertIsInstance(state.get("name"), str)
    tc.assertTrue(bool(str(state.get("name", "")).strip()), "statblock.name must be non-empty")
    tc.assertIsInstance(state.get("slug"), str)
    tc.assertIn(state.get("size_cat"), VALID_SIZE_CATS, f"invalid size_cat: {state.get('size_cat')!r}")

    for ik in ("ac", "hp_cur", "hp_max", "hp_temp"):
        tc.assertTrue(_is_strict_int(state.get(ik)), f"statblock.{ik} must be strict int, got {state.get(ik)!r}")
    tc.assertTrue(1 <= int(state["hp_max"]) <= 99999, f"statblock.hp_max out of 1..99999: {state['hp_max']}")
    tc.assertGreaterEqual(int(state["hp_cur"]), 0)
    tc.assertGreaterEqual(int(state["hp_temp"]), 0)
    tc.assertIsInstance(state.get("hp_locked"), bool)
    tc.assertIsInstance(state.get("statblock_locked"), bool)
    tc.assertIsInstance(state.get("cr_num"), (int, float))
    tc.assertNotIsInstance(state.get("cr_num"), bool)

    ab = state.get("abilities")
    tc.assertIsInstance(ab, dict)
    assert isinstance(ab, dict)
    tc.assertEqual(set(ab.keys()), set(ABILITY_KEYS))
    for k, v in ab.items():
        tc.assertTrue(_is_strict_int(v), f"statblock.abilities.{k} must be int, got {v!r}")

    for arr_k in ("traits", "actions"):
        arr = state.get(arr_k)
        tc.assertIsInstance(arr, list)
        assert isinstance(arr, list)
        tc.assertLessEqual(len(arr), 32, f"statblock.{arr_k} exceeds max 32: {len(arr)}")
    for arr_k in ("bonus_actions", "reactions", "legendary_actions"):
        tc.assertIsInstance(state.get(arr_k), list)

    if expected_name is not None:
        tc.assertEqual(state["name"], expected_name)
    if expected_hp_cur is not None:
        tc.assertEqual(state["hp_cur"], expected_hp_cur)
    if expected_hp_max is not None:
        tc.assertEqual(state["hp_max"], expected_hp_max)
    if expected_hp_temp is not None:
        tc.assertEqual(state["hp_temp"], expected_hp_temp)
    if expected_ac is not None:
        tc.assertEqual(state["ac"], expected_ac)
    if expected_size is not None:
        tc.assertEqual(state["size_cat"], expected_size)
    if expected_cr is not None:
        tc.assertAlmostEqual(float(state["cr_num"]), float(expected_cr), places=3)
    if require_hp_locked is not None:
        tc.assertIs(state["hp_locked"], require_hp_locked)
    if require_statblock_locked is not None:
        tc.assertIs(state["statblock_locked"], require_statblock_locked)

    return state


def assert_no_monster_statblock_comp(tc: unittest.TestCase, entity: dict[str, Any]) -> None:
    comp = get_component(entity, "comp_monster_statblock.gd")
    tc.assertIsNone(comp, f"Entity {entity.get('display_name')!r} unexpectedly has comp_monster_statblock.gd")


def assert_valid_stat_bubble_comp(
    tc: unittest.TestCase,
    entity: dict[str, Any],
    *,
    expected_auto_bridge: bool | None = None,
    expected_hp_cur: int | None = None,
    allowed_hp_cur: Iterable[int] | None = None,
    expected_hp_max: int | None = None,
    expected_shield: int | None = None,
    expected_ac: int | None = None,
    expected_show_ac: bool | None = None,
    expected_show_shield: bool | None = None,
    expected_locked: bool | None = None,
) -> dict[str, Any]:
    """Validate parked `comp_stat_bubble.gd` component against FUS `comp_stat_bubble.gd`."""
    comp = get_component(entity, "comp_stat_bubble.gd")
    tc.assertIsNotNone(comp, f"Entity {entity.get('display_name')!r} missing comp_stat_bubble.gd")
    assert comp is not None
    tc.assertEqual(comp.get("script"), COMP_STAT_BUBBLE_SCRIPT)
    tc.assertIs(bool(comp.get("parked", False)), False, f"comp_stat_bubble on {entity.get('display_name')!r} must have parked=False")
    tc.assertNotIn("manual", comp, f"comp_stat_bubble on {entity.get('display_name')!r} must NOT set 'manual'")

    state = comp.get("state")
    tc.assertIsInstance(state, dict)
    assert isinstance(state, dict)
    assert_pure_string_keys(tc, state, f"stat_bubble[{entity.get('display_name')}]")
    tc.assertEqual(set(state.keys()), STAT_BUBBLE_STATE_KEYS, f"StatBubble keys mismatch on {entity.get('display_name')!r}")

    for ik in ("schema_version", "hp_cur", "hp_max", "shield", "ac"):
        tc.assertTrue(_is_strict_int(state.get(ik)), f"stat_bubble.{ik} must be strict int, got {state.get(ik)!r}")
    tc.assertEqual(state["schema_version"], 1)
    tc.assertTrue(0 <= int(state["hp_cur"]) <= 99999, f"hp_cur out of 0..99999: {state['hp_cur']}")
    tc.assertTrue(1 <= int(state["hp_max"]) <= 99999, f"hp_max out of 1..99999: {state['hp_max']}")
    tc.assertTrue(0 <= int(state["shield"]) <= 9999, f"shield out of 0..9999: {state['shield']}")
    tc.assertTrue(0 <= int(state["ac"]) <= 99, f"ac out of 0..99: {state['ac']}")

    for bk in ("show_shield", "show_ac", "auto_bridge", "locked"):
        tc.assertIsInstance(state.get(bk), bool, f"stat_bubble.{bk} must be bool")
    tc.assertIn(state.get("anchor_pos"), VALID_ANCHOR_POS)

    if expected_auto_bridge is not None:
        tc.assertIs(state["auto_bridge"], expected_auto_bridge, f"auto_bridge mismatch on {entity.get('display_name')!r}")
    if expected_hp_cur is not None:
        tc.assertEqual(state["hp_cur"], expected_hp_cur, f"hp_cur mismatch on {entity.get('display_name')!r}")
    if allowed_hp_cur is not None:
        allowed_set = set(allowed_hp_cur)
        tc.assertIn(state["hp_cur"], allowed_set, f"hp_cur {state['hp_cur']} not in {allowed_set} on {entity.get('display_name')!r}")
    if expected_hp_max is not None:
        tc.assertEqual(state["hp_max"], expected_hp_max, f"hp_max mismatch on {entity.get('display_name')!r}")
    if expected_shield is not None:
        tc.assertEqual(state["shield"], expected_shield, f"shield mismatch on {entity.get('display_name')!r}")
    if expected_ac is not None:
        tc.assertEqual(state["ac"], expected_ac, f"ac mismatch on {entity.get('display_name')!r}")
    if expected_show_ac is not None:
        tc.assertIs(state["show_ac"], expected_show_ac)
    if expected_show_shield is not None:
        tc.assertIs(state["show_shield"], expected_show_shield)
    if expected_locked is not None:
        tc.assertIs(state["locked"], expected_locked)

    return state


def assert_no_stat_bubble_comp(tc: unittest.TestCase, entity: dict[str, Any]) -> None:
    comp = get_component(entity, "comp_stat_bubble.gd")
    tc.assertIsNone(comp, f"Entity {entity.get('display_name')!r} unexpectedly has comp_stat_bubble.gd: {comp!r}")


def assert_pc_statblock_mutual_exclusion(tc: unittest.TestCase, world: dict[str, Any]) -> None:
    """No BoardToken linked to a `dnd_character_sheet` card may also carry `comp_monster_statblock.gd`."""
    linked_uids = {
        str(card.get("entity_uid", ""))
        for card in get_dnd_cards(world).values()
        if str(card.get("entity_uid", "")) != ""
    }
    for ent in get_entities(world):
        if str(ent.get("id", "")) in linked_uids:
            assert_no_monster_statblock_comp(tc, ent)


def assert_pf2e_system_isolation(tc: unittest.TestCase, world: dict[str, Any]) -> None:
    """PF2e worlds must never emit D&D character sheet cards or `comp_monster_statblock.gd`."""
    assert_no_dnd_character_sheet_cards(tc, world)
    for ent in get_entities(world):
        assert_no_monster_statblock_comp(tc, ent)


def assert_module_enable_guidance_warning(tc: unittest.TestCase, result: ProbeCaseResult) -> None:
    warnings = [str(w) for w in result.host_trace.get("warnings", [])]
    for w in warnings:
        low = w.lower()
        for tok in ("missing", "not found", "pw_remote", "map bg", "tile.png", "pc.png", "npc.png", "fail", "error"):
            tc.assertNotIn(tok, low, f"[{result.case_id}] Forbidden warning token {tok!r} in {w!r}")
    joined = "\n".join(warnings)
    if "pf2e" in joined.lower() or "pathfinder 2e" in joined.lower():
        tc.assertIn(
            "属性气泡",
            joined,
            f"[{result.case_id}] Expected PF2e stat-bubble guidance warning, got warnings={warnings!r}",
        )


def assert_world_byte_budgets(tc: unittest.TestCase, result: ProbeCaseResult, *, probe_mode: bool = True) -> None:
    meta = result.prepare_meta
    tc.assertLessEqual(int(meta.get("serialized_bytes", 0)), 32 * 1024 * 1024)
    entry_limit = 6 * 1024 * 1024 if probe_mode else 16 * 1024 * 1024
    total_limit = 8 * 1024 * 1024 if probe_mode else 24 * 1024 * 1024
    tc.assertLessEqual(int(meta.get("modules_max_entry_var_bytes", 0)), entry_limit)
    tc.assertLessEqual(int(meta.get("modules_var_bytes", 0)), total_limit)


__all__ = [
    "ABILITY_KEYS",
    "COMP_MONSTER_STATBLOCK_SCRIPT",
    "COMP_STAT_BUBBLE_SCRIPT",
    "DND_SHEET_HARD_MAX_BYTES",
    "DND_SHEET_MAX_CARDS",
    "DND_SHEET_MAX_GUESSES",
    "DND_SHEET_SYNC_BUDGET_BYTES",
    "STANDARD_SKILLS",
    "STATBLOCK_KEYS",
    "STAT_BUBBLE_STATE_KEYS",
    "assert_case_clean",
    "assert_module_enable_guidance_warning",
    "assert_no_dnd_character_sheet_cards",
    "assert_no_monster_statblock_comp",
    "assert_no_stat_bubble_comp",
    "assert_pc_statblock_mutual_exclusion",
    "assert_pf2e_system_isolation",
    "assert_pure_string_keys",
    "assert_valid_dnd_character_sheet_module",
    "assert_valid_inspect_ok",
    "assert_valid_monster_statblock_comp",
    "assert_valid_practice_world_v3",
    "assert_valid_stat_bubble_comp",
    "assert_world_byte_budgets",
    "estimate_card_bytes",
    "find_dnd_card_by_name",
    "find_units_by_name",
    "get_dnd_cards",
    "get_dnd_character_sheet_entry",
]
