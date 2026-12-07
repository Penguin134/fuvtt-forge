"""Unit & Host-Parity Tests for Milestone M1 (`dnd_character_sheet`, `monster_compendium`, `stat_bubbles`).

Covers:
1. `TestFvttR1SyncStaticHygiene`: UTF-8 no BOM, LF-only, `extends RefCounted`, no `class_name`/`preload(`/
   cross-file `load(` in `src/`/`JSON.parse_string`/local paths, exact 35-script lock in `shared/sdk/fu_sdk/`,
   `module_registry.gd` 35 catalog entries (9 core + 26 optional), and 6-setting `plugin.json` contract.
2. `TestFvttR1SyncWithGodot`: Headless Godot execution of `entry.gd:prepare_import()` across:
   - FVTT v9 (`data.*`, embedded items, `actorData` token HP override) & v14 LevelDB (`!actors.items!`,
     `!scenes.tokens.delta!` token HP/AC override),
   - `dnd_character_sheet` v2 (`<= 64` cap prioritizing placed PCs, 32-hex `card_id` & `entity_uid`
     preferring active scene, 18 `STANDARD_SKILLS`, triples, `<= 35 KiB`/card compaction, `import_characters=false`),
   - `comp_monster_statblock.gd` (`parked: true`, no `manual`, 37 `STATBLOCK_KEYS`, strict `TYPE_INT` vitals,
     token override parity, mutual exclusion with PC sheets, `import_monsters=false`),
   - `comp_stat_bubble.gd` (`parked: true`, no `manual`, 10-key state, `auto_bridge`, `hp_max==0` skip,
     safe guidance warning without `tier3_combinations` forbidden substrings),
   - Non-D&D (`system="pf2e"`) guard (zero `dnd_character_sheet` and zero `comp_monster_statblock.gd`),
   - Real `bgdia.zip` regression (`var_to_bytes` roundtrip, `actorData` overrides, `Demon Grinder` Gargantuan),
   - Direct validation against staged `<FUS_REPO_DIR>` host schemas (`card_schema.gd`, `monster_schema.gd`,
     `comp_monster_statblock.gd`, `comp_stat_bubble.gd`, `state_value.gd`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unittest
import uuid

_TESTS_DIR = Path(__file__).resolve().parent
_TOOLS_DIR = _TESTS_DIR.parent
_WORKSPACE_ROOT = _TOOLS_DIR.parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from fuvtt_devtools.env_config import load_config  # noqa: E402
from fuvtt_devtools.host_verifier import _stage_fus_repo_readonly, analyze_godot_logs  # noqa: E402
from e2e_fvtt_importer.fixtures import (  # noqa: E402
    build_v14_world,
    build_v9_world,
    make_png_bytes,
    make_v14_world_json,
    make_v9_actor,
    make_v9_scene,
    make_v9_token,
    make_v9_world_json,
    pack_world_zip,
    redact_bgdia_path,
    resolve_bgdia_zip_path,
    write_json_file,
)

MOD_DIR = _WORKSPACE_ROOT / "mods" / "fvtt-world-importer"
SRC_DIR = MOD_DIR / "src"
SDK_DIR = _WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk"
TEST_TMP_ROOT = _WORKSPACE_ROOT / ".cache" / "test_tmp"

FORBIDDEN_WARNING_TOKENS = (
    "missing",
    "not found",
    "pw_remote",
    "map bg",
    "tile.png",
    "pc.png",
    "npc.png",
    "fail",
    "error",
)

EXPECTED_SETTING_IDS = {
    "proxy",
    "import_scenes",
    "import_characters",
    "import_monsters",
    "include_hidden",
    "skip_missing_assets",
}

EXPECTED_STATBLOCK_KEYS = {
    "schema_version", "slug", "name", "name_en", "source", "token_url", "token_fallback_url",
    "size_cat", "creature_type", "type_detail", "alignment", "cr", "cr_num", "ac", "ac_note",
    "hp_cur", "hp_max", "hp_temp", "hp_formula", "hp_locked", "statblock_locked", "speed_text",
    "abilities", "saves_text", "skills_text", "vuln_text", "resist_text", "immune_text",
    "cond_immune_text", "senses", "languages_text", "traits", "actions", "bonus_actions",
    "reactions", "legendary_header", "legendary_actions",
}

EXPECTED_BUBBLE_KEYS = {
    "schema_version", "hp_cur", "hp_max", "shield", "ac",
    "show_shield", "show_ac", "auto_bridge", "anchor_pos", "locked",
}

EXPECTED_STANDARD_SKILLS = [
    ("运动", "str"), ("特技", "dex"), ("巧手", "dex"), ("隐匿", "dex"),
    ("调查", "int"), ("奥秘", "int"), ("历史", "int"), ("自然", "int"),
    ("宗教", "int"), ("察觉", "wis"), ("洞悉", "wis"), ("驯兽", "wis"),
    ("医药", "wis"), ("求生", "wis"), ("游说", "cha"), ("欺瞒", "cha"),
    ("威吓", "cha"), ("表演", "cha"),
]


class _MockHostBridge:
    pass


_IMPORT_PROBE_GD = r'''extends SceneTree


class MockHostBridge:
	extends RefCounted

	var root: String = ""
	var cache: String = ""
	var destination: String = ""
	var file: String = ""
	var settings: Dictionary = {}
	var expected_sha256: String = ""
	var progress_log: Array[String] = []
	var warnings: Array[String] = []
	var archived_urls: Array[String] = []

	func cancelled() -> bool:
		return false

	func report(text: String) -> void:
		progress_log.append(text)

	func warn(text: String) -> void:
		warnings.append(text)

	func empty_world() -> Dictionary:
		var floor_uid: String = "fus.floor.mock.1f".sha256_text().left(32)
		var entity_uid: String = ("fus.layer.default.v1:" + floor_uid).sha256_text().left(32)
		var map_uid: String = ("fus.layer.map:" + floor_uid).sha256_text().left(32)
		var obstacle_uid: String = ("fus.layer.obstacle:" + floor_uid).sha256_text().left(32)
		return {
			"ok": true,
			"data": {
				"format": "fus.practice.world",
				"version": 3,
				"catalog": {
					"floor_identity_version": 1,
					"floors": [{"id": 0, "floor_uid": floor_uid, "name": "1F", "color": Color(0.28, 0.65, 0.40)}],
					"layers": {
						"schema": "fus.floor_layers.v2",
						"floors": [{
							"floor_uid": floor_uid,
							"default_layer_uid": entity_uid,
							"layers": [
								{"layer_uid": map_uid, "name": "地图底图", "kind": "map", "visible": true, "locked": false, "persistent": true, "access": "all", "viewers": []},
								{"layer_uid": entity_uid, "name": "实体", "kind": "entity", "visible": true, "locked": false, "persistent": true, "access": "all", "viewers": []},
								{"layer_uid": obstacle_uid, "name": "障碍物", "kind": "obstacle", "visible": true, "locked": false, "persistent": true, "access": "host", "viewers": []},
							],
						}],
					},
					"active_floor_uid": floor_uid,
				},
				"entity_state": {"version": 3, "entities": []},
				"members": [],
				"modules": {"version": 2, "entries": {}},
			},
		}

	func archive_image(url: String, _proxy: String = "") -> Dictionary:
		archived_urls.append(url)
		if url.is_empty():
			return {"ok": false, "reason": "empty_url", "reference": ""}
		var ref_id: String = url.sha256_text().left(16)
		return {"ok": true, "reference": "asset://%s.png" % (ref_id + ref_id + ref_id + ref_id), "size": Vector2(128.0, 128.0), "bytes": 512}

	func archive_image_bytes(bytes: PackedByteArray, ext: String = "png") -> Dictionary:
		if bytes.is_empty():
			return {"ok": false, "reason": "empty_bytes", "reference": ""}
		var h: String = Marshalls.raw_to_base64(bytes).sha256_text().left(64)
		return {"ok": true, "reference": "asset://%s.%s" % [h, ext], "size": Vector2(128.0, 128.0), "bytes": bytes.size()}


func _get_arg(prefix: String) -> String:
	for a: String in OS.get_cmdline_user_args():
		if a.begins_with(prefix):
			return a.substr(prefix.length())
	return ""


func _summarize_world(world: Dictionary, warnings: Array[String], bin_path: String) -> Dictionary:
	var raw_bytes: PackedByteArray = var_to_bytes(world)
	var decoded_v: Variant = bytes_to_var(raw_bytes)
	var roundtrip_ok: bool = (decoded_v is Dictionary) and ((decoded_v as Dictionary).size() == world.size())
	if not bin_path.is_empty():
		var bf: FileAccess = FileAccess.open(bin_path, FileAccess.WRITE)
		if bf != null:
			bf.store_buffer(raw_bytes)
			bf.close()

	var mods: Dictionary = world.get("modules", {}) as Dictionary
	var entries: Dictionary = mods.get("entries", {}) as Dictionary
	var has_sheet_mod: bool = entries.has("dnd_character_sheet")
	var sheet_entry: Dictionary = entries.get("dnd_character_sheet", {}) if has_sheet_mod else {}
	var sheet_state: Dictionary = sheet_entry.get("state", {}) if sheet_entry is Dictionary else {}
	var cards_raw: Dictionary = sheet_state.get("cards", {}) if sheet_state.get("cards", null) is Dictionary else {}
	var cards_summary: Dictionary = {}
	var max_card_bytes: int = 0
	for cid_v: Variant in cards_raw.keys():
		var cid: String = str(cid_v)
		var card: Dictionary = cards_raw[cid_v] as Dictionary
		var cb: int = var_to_bytes(card).size()
		if cb > max_card_bytes:
			max_card_bytes = cb
		var idn: Dictionary = card.get("identity", {}) as Dictionary
		var cname: String = str(idn.get("character_name", ""))
		cards_summary[cname] = {
			"card_id": str(card.get("card_id", "")),
			"key_is_string": cid_v is String,
			"schema_version": card.get("schema_version", -1),
			"owner": card.get("owner", ""),
			"access": card.get("access", null),
			"visibility": card.get("visibility", ""),
			"entity_uid": str(card.get("entity_uid", "")),
			"portrait_ref": str(idn.get("portrait_ref", "")),
			"race": idn.get("race", {}),
			"classes": card.get("classes", []),
			"total_level": card.get("total_level", {}),
			"proficiency_bonus": card.get("proficiency_bonus", {}),
			"abilities": card.get("abilities", {}),
			"skills": card.get("skills", []),
			"combat": card.get("combat", {}),
			"spellcasting": card.get("spellcasting", {}),
			"features": card.get("features", {}),
			"special_resources": card.get("special_resources", []),
			"inventory": card.get("inventory", {}),
			"background": card.get("background", {}),
			"card_bytes": cb,
		}

	var ents_raw: Array = (world.get("entity_state", {}) as Dictionary).get("entities", [])
	var unit_summaries: Array = []
	for e_v: Variant in ents_raw:
		if not (e_v is Dictionary):
			continue
		var ent: Dictionary = e_v as Dictionary
		if str(ent.get("entity_type", "")) != "unit":
			continue
		var comps: Array = ent.get("components", []) as Array
		var sb_comp: Dictionary = {}
		var bb_comp: Dictionary = {}
		for c_v: Variant in comps:
			if not (c_v is Dictionary):
				continue
			var cd: Dictionary = c_v as Dictionary
			var spath: String = str(cd.get("script", ""))
			if spath == "res://modules/monster_compendium/comp_monster_statblock.gd":
				sb_comp = {
					"parked": cd.get("parked", null),
					"has_manual": cd.has("manual"),
					"state": cd.get("state", {}),
					"ac_is_int": (cd.get("state", {}) as Dictionary).get("ac", null) is int,
					"hp_cur_is_int": (cd.get("state", {}) as Dictionary).get("hp_cur", null) is int,
					"hp_max_is_int": (cd.get("state", {}) as Dictionary).get("hp_max", null) is int,
					"hp_temp_is_int": (cd.get("state", {}) as Dictionary).get("hp_temp", null) is int,
					"cr_num_is_float": (cd.get("state", {}) as Dictionary).get("cr_num", null) is float,
					"hp_locked_is_bool": (cd.get("state", {}) as Dictionary).get("hp_locked", null) is bool,
					"statblock_locked_is_bool": (cd.get("state", {}) as Dictionary).get("statblock_locked", null) is bool,
				}
			elif spath == "res://modules/stat_bubbles/comp_stat_bubble.gd":
				bb_comp = {
					"parked": cd.get("parked", null),
					"has_manual": cd.has("manual"),
					"state": cd.get("state", {}),
				}
		unit_summaries.append({
			"id": str(ent.get("id", "")),
			"display_name": str(ent.get("display_name", "")),
			"monster_statblock": sb_comp,
			"stat_bubble": bb_comp,
		})

	return {
		"roundtrip_ok": roundtrip_ok,
		"world_bytes": raw_bytes.size(),
		"modules_bytes": var_to_bytes(mods).size(),
		"sheet_entry_bytes": var_to_bytes(sheet_entry).size() if has_sheet_mod else 0,
		"has_dnd_character_sheet": has_sheet_mod,
		"sheet_version": sheet_entry.get("version", -1) if has_sheet_mod else -1,
		"sheet_schema_version": sheet_state.get("schema_version", -1) if has_sheet_mod else -1,
		"cards_count": cards_raw.size(),
		"max_card_bytes": max_card_bytes,
		"cards": cards_summary,
		"units": unit_summaries,
		"warnings": warnings,
	}


func _init() -> void:
	var cfg_path: String = _get_arg("--cfg=")
	var out_path: String = _get_arg("--out=")
	var jf: FileAccess = FileAccess.open(cfg_path, FileAccess.READ)
	var j := JSON.new()
	if jf == null or j.parse(jf.get_as_text()) != OK or not (j.data is Dictionary):
		quit(2)
		return
	if jf != null:
		jf.close()
	var cfg: Dictionary = j.data as Dictionary

	var entry_scr: Script = load("res://mods/fvtt-world-importer/entry.gd") as Script
	var entry: RefCounted = entry_scr.new()

	var results: Dictionary = {}
	var cases: Array = cfg.get("cases", []) as Array
	for case_v: Variant in cases:
		var c: Dictionary = case_v as Dictionary
		var cid: String = str(c["id"])
		var host := MockHostBridge.new()
		host.root = str(c.get("root", ""))
		host.cache = str(c.get("cache", ""))
		host.destination = str(c.get("destination", ""))
		host.file = str(c["path"])
		var opts: Dictionary = c.get("options", {}) as Dictionary
		var prep: Dictionary = entry.prepare_import(str(c["path"]), opts, host)
		if not bool(prep.get("ok", false)):
			results[cid] = {"ok": false, "reason": str(prep.get("reason", "unknown")), "warnings": host.warnings}
			continue
		var sum: Dictionary = _summarize_world(prep["world"] as Dictionary, host.warnings, str(c.get("bin_out", "")))
		sum["ok"] = true
		results[cid] = sum

	var sheet_scr: Script = load("res://mods/fvtt-world-importer/src/fvtt_dnd_sheet_builder.gd") as Script
	var overflow_checks: Dictionary = {
		"ovf_pos_str": str(sheet_scr._to_int("9999999999999999999999999", -9999)),
		"ovf_neg_str": str(sheet_scr._to_int("-9999999999999999999999999", -9999)),
		"ovf_i64_plus1": str(sheet_scr._to_int("9223372036854775808", -9999)),
		"ovf_i64_minus1": str(sheet_scr._to_int("-9223372036854775809", -9999)),
		"exact_i64_max_ok": sheet_scr._to_int("9223372036854775807", -9999) == 9223372036854775807,
		"exact_i64_min_ok": sheet_scr._to_int("-9223372036854775808", -9999) == (-9223372036854775807 - 1),
		"core_major_ovf": entry._parse_core_major({"coreVersion": "9999999999999999999999999.0.0"}),
		"core_major_valid": entry._parse_core_major({"coreVersion": "13.344"}),
	}
	results["_int64_overflow_checks"] = overflow_checks

	var out_f: FileAccess = FileAccess.open(out_path, FileAccess.WRITE)
	out_f.store_string(JSON.stringify({"ok": true, "results": results}))
	out_f.close()
	quit(0)
'''


_FUS_SCHEMA_PROBE_GD = r'''extends SceneTree


func _get_arg(prefix: String) -> String:
	for a: String in OS.get_cmdline_user_args():
		if a.begins_with(prefix):
			return a.substr(prefix.length())
	return ""


func _init() -> void:
	var cfg_path: String = _get_arg("--cfg=")
	var out_path: String = _get_arg("--out=")
	var jf: FileAccess = FileAccess.open(cfg_path, FileAccess.READ)
	var j := JSON.new()
	if jf == null or j.parse(jf.get_as_text()) != OK or not (j.data is Dictionary):
		quit(2)
		return
	jf.close()
	var cfg: Dictionary = j.data as Dictionary

	var CardSchema: Script = load("res://modules/dnd_character_sheet/model/card_schema.gd") as Script
	var DndSheetFeature: Script = load("res://modules/dnd_character_sheet/feature_dnd_character_sheet.gd") as Script
	var MonsterSchema: Script = load("res://modules/monster_compendium/monster_schema.gd") as Script
	var StatBubbleComp: Script = load("res://modules/stat_bubbles/comp_stat_bubble.gd") as Script
	var MonsterComp: Script = load("res://modules/monster_compendium/comp_monster_statblock.gd") as Script
	var Values: Script = load("res://scenes/entities/state_value.gd") as Script

	var out: Dictionary = {}
	var dnd_feat = DndSheetFeature.new()
	var sb_comp_inst = MonsterComp.new()
	var bb_comp_inst = StatBubbleComp.new()
	var bins: Array = cfg.get("bins", []) as Array
	for b_v: Variant in bins:
		var b: Dictionary = b_v as Dictionary
		var bid: String = str(b["id"])
		var bpath: String = str(b["bin_path"])
		var bf: FileAccess = FileAccess.open(bpath, FileAccess.READ)
		var world_v: Variant = bytes_to_var(bf.get_buffer(bf.get_length()))
		bf.close()
		var world: Dictionary = world_v as Dictionary
		var entries: Dictionary = (world.get("modules", {}) as Dictionary).get("entries", {}) as Dictionary

		var cards_checked: int = 0
		var cards_valid: int = 0
		var cards_bytes_ok: int = 0
		var cards_values_ok: int = 0
		var dnd_feature_prepare_ok: bool = true
		var dnd_feature_prepare_reason: String = ""
		if entries.has("dnd_character_sheet"):
			var sh_state: Dictionary = (entries["dnd_character_sheet"] as Dictionary).get("state", {}) as Dictionary
			var prep_res: Dictionary = dnd_feat.prepare_module_state(sh_state)
			dnd_feature_prepare_ok = bool(prep_res.get("ok", false))
			dnd_feature_prepare_reason = str(prep_res.get("reason", ""))
			var raw_cards: Dictionary = sh_state.get("cards", {}) as Dictionary
			for cid: Variant in raw_cards.keys():
				cards_checked += 1
				var cdict: Dictionary = raw_cards[cid] as Dictionary
				if Values.is_data(cdict):
					cards_values_ok += 1
				if CardSchema.valid_card(cdict):
					cards_valid += 1
				if var_to_bytes(cdict).size() <= 35 * 1024:
					cards_bytes_ok += 1
				var norm_c: Dictionary = CardSchema.normalize_card(cdict)
				if not CardSchema.valid_card(norm_c):
					cards_valid -= 1

		var monsters_checked: int = 0
		var monsters_valid: int = 0
		var bubbles_checked: int = 0
		var bubbles_valid: int = 0

		var ents: Array = (world.get("entity_state", {}) as Dictionary).get("entities", []) as Array
		for e_v: Variant in ents:
			if not (e_v is Dictionary):
				continue
			var ent: Dictionary = e_v as Dictionary
			for comp_v: Variant in (ent.get("components", []) as Array):
				if not (comp_v is Dictionary):
					continue
				var comp: Dictionary = comp_v as Dictionary
				var sp: String = str(comp.get("script", ""))
				var st: Dictionary = comp.get("state", {}) as Dictionary
				if sp == "res://modules/monster_compendium/comp_monster_statblock.gd":
					monsters_checked += 1
					if Values.is_data(st) and MonsterSchema.valid_statblock(st) and sb_comp_inst.accepts_state(st):
						monsters_valid += 1
				elif sp == "res://modules/stat_bubbles/comp_stat_bubble.gd":
					bubbles_checked += 1
					if Values.is_data(st) and bb_comp_inst.accepts_state(st) and bb_comp_inst.apply_state(st):
						bubbles_valid += 1

		out[bid] = {
			"cards_checked": cards_checked,
			"cards_valid": cards_valid,
			"cards_bytes_ok": cards_bytes_ok,
			"cards_values_ok": cards_values_ok,
			"dnd_feature_prepare_ok": dnd_feature_prepare_ok,
			"dnd_feature_prepare_reason": dnd_feature_prepare_reason,
			"monsters_checked": monsters_checked,
			"monsters_valid": monsters_valid,
			"bubbles_checked": bubbles_checked,
			"bubbles_valid": bubbles_valid,
		}

	dnd_feat.free()
	sb_comp_inst.free()
	bb_comp_inst.free()
	var out_f: FileAccess = FileAccess.open(out_path, FileAccess.WRITE)
	out_f.store_string(JSON.stringify({"ok": true, "results": out}))
	out_f.close()
	quit(0)
'''


class TestFvttR1SyncStaticHygiene(unittest.TestCase):
    """Static hygiene, 35-script SDK lock, and manifest contracts."""

    def test_gd_hygiene_and_plugin_json(self) -> None:
        for rel in (
            "entry.gd",
            "src/fvtt_normalizer.gd",
            "src/fvtt_dnd_sheet_builder.gd",
            "src/fuvtt_mapper.gd",
        ):
            fpath = MOD_DIR / rel
            self.assertTrue(fpath.is_file(), f"Missing {fpath}")
            raw = fpath.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{rel} must not have UTF-8 BOM")
            self.assertNotIn(b"\r", raw, f"{rel} must use LF-only line endings")
            text = raw.decode("utf-8")
            self.assertTrue(text.startswith("extends RefCounted\n"), f"{rel} must start with 'extends RefCounted'")
            self.assertNotRegex(text, r"(?m)^\s*class_name\b", f"{rel} must not declare class_name")
            self.assertNotIn("preload(", text, f"{rel} must not call preload()")
            self.assertNotIn("JSON.parse_string", text, f"{rel} must not call JSON.parse_string")
            self.assertNotRegex(
                text,
                r"(?i)(?:[a-z]:\\\\Users\\\\|[a-z]:/Users/|/Users/|/home/|AppData[/\\\\]Local)",
                f"{rel} must not contain machine-local paths",
            )
            if rel.startswith("src/"):
                self.assertNotIn("load(", text, f"{rel} must not call cross-file load()")

        pj = json.loads((MOD_DIR / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual({s["id"] for s in pj["settings"]}, EXPECTED_SETTING_IDS)

    def test_sdk_35_script_lock_and_module_registry_sync(self) -> None:
        sdk_scripts = sorted(p.relative_to(SDK_DIR).as_posix() for p in SDK_DIR.rglob("*.gd"))
        self.assertEqual(len(sdk_scripts), 35, f"Expected exact 35 .gd scripts in fu_sdk, got {len(sdk_scripts)}")
        reg_text = (SDK_DIR / "plugins" / "module_registry.gd").read_text(encoding="utf-8")
        for mod_id in ("entity_box", "avg", "dnd_character_sheet", "monster_compendium", "stat_bubbles"):
            self.assertIn(f'"{mod_id}"', reg_text)
        self.assertIn("35 个目录模块（9 核心 + 26 可选）", reg_text)


class TestFvttR1SyncWithGodot(unittest.TestCase):
    """End-to-end headless Godot + FUS host-schema parity checks for M1 Features #2-#4."""

    run_dir: Path | None = None
    results: dict = {}
    fus_schema_results: dict = {}
    bgdia_zip: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cfg = load_config(_WORKSPACE_ROOT)
        godot_bin = cfg.godot_bin
        if godot_bin is None or not godot_bin.is_file():
            raise unittest.SkipTest("GODOT_BIN not configured in .env.local; skipping headless Godot tests")

        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        cls.run_dir = TEST_TMP_ROOT / f"fvtt_r1_sync_{uuid.uuid4().hex[:10]}"
        probe_dir = cls.run_dir / "probe_proj"
        probe_dir.mkdir(parents=True, exist_ok=True)
        (probe_dir / "project.godot").write_bytes(
            b'config_version=5\n\n[application]\nconfig/name="fvtt_r1_sync_test"\n'
        )
        shutil.copytree(MOD_DIR, probe_dir / "mods" / "fvtt-world-importer")
        shutil.copytree(SDK_DIR, probe_dir / "shared" / "sdk" / "fu_sdk")
        (probe_dir / "probe.gd").write_bytes(_IMPORT_PROBE_GD.encode("utf-8"))

        fixtures_dir = cls.run_dir / "fixtures"
        fixtures_dir.mkdir(parents=True, exist_ok=True)
        bins_dir = cls.run_dir / "bins"
        bins_dir.mkdir(parents=True, exist_ok=True)

        png_bytes = make_png_bytes(4, 4)

        # Case A: v9 world with multi-scene PC, unplaced PC, D&D NPC with actions/bonus/reaction/legendary,
        # unlinked NPC token with actorData override (value: 0 defeated), hp_max=0 NPC, dangling token
        valen_items = [
            {"_id": "cls1", "name": "Fighter", "type": "class", "system": {"identifier": "fighter", "levels": 5, "hitDice": "d10", "hitDiceUsed": 1}},
            {"_id": "sub1", "name": "Battle Master", "type": "subclass", "system": {"classIdentifier": "fighter"}},
            {"_id": "race1", "name": "Human", "type": "race", "system": {}},
            {"_id": "bg1", "name": "Soldier", "type": "background", "system": {}},
            {"_id": "wp1", "name": "Longsword", "type": "weapon", "system": {"equipped": True, "proficient": True, "actionType": "mwak", "attackBonus": 1, "damage": {"parts": [["1d8+3", "slashing"]]}, "properties": ["ver"], "description": {"value": "<p>Fine steel blade.</p>"}}},
            {"_id": "arm1", "name": "Chain Mail", "type": "equipment", "system": {"equipped": True, "quantity": 1, "weight": 55, "armor": {"type": "heavy", "value": 16, "dex": 0}}},
            {"_id": "shd1", "name": "Shield", "type": "equipment", "system": {"equipped": True, "quantity": 1, "weight": 6, "armor": {"type": "shield", "value": 2}}},
            {"_id": "sp1", "name": "Magic Missile", "type": "spell", "system": {"level": 1, "preparation": {"mode": "prepared", "prepared": True}, "description": {"value": "<p>Force darts.</p>"}}},
            {"_id": "ft1", "name": "Second Wind", "type": "feat", "system": {"type": {"value": "class"}, "uses": {"value": 1, "max": 1, "per": "sr"}, "description": {"value": "<p>Regain HP.</p>"}}},
        ]
        valen = make_v9_actor(
            "pc_valen", "Valen", actor_type="character",
            abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
            ac_flat=None, ac_calc="default",
            hp_value=38, hp_max=44, level=5,
            img="assets/valen.png", items=valen_items,
            extra_details={"alignment": "Lawful Good", "trait": "Brave"},
        )
        valen["data"]["attributes"]["hp"]["temp"] = 5
        valen["data"]["abilities"] = {
            "str": {"value": 16, "proficient": 1},
            "dex": {"value": 14, "proficient": 0},
            "con": {"value": 14, "proficient": 1},
            "int": {"value": 10, "proficient": 0},
            "wis": {"value": 12, "proficient": 0},
            "cha": {"value": 8, "proficient": 0},
        }
        valen["data"]["skills"] = {
            "ath": {"value": 1},
            "prc": {"value": 2},
            "dec": {"value": 0},
        }
        valen["data"]["currency"] = {"pp": 1, "gp": 50, "ep": 0, "sp": 12, "cp": 5}
        valen["data"]["spells"] = {"spell1": {"value": 2, "max": 3}}
        valen["data"]["traits"] = {"size": "med", "di": {"value": ["poison"]}, "languages": {"value": ["common"]}}
        unplaced_pc = make_v9_actor("pc_unplaced", "Elara", actor_type="character", hp_value=18, hp_max=20, level=3)
        goblin_items = [
            {"_id": "gw1", "name": "Scimitar", "type": "weapon", "system": {"actionType": "mwak", "damage": {"parts": [["1d6+2", "slashing"]]}, "description": {"value": "Slash."}}},
            {"_id": "gf1", "name": "Nimble Escape", "type": "feat", "system": {"activation": {"type": "bonus"}, "description": {"value": "Disengage or Hide."}}},
            {"_id": "gf2", "name": "Parry", "type": "feat", "system": {"activation": {"type": "reaction"}, "description": {"value": "Add +2 AC."}}},
            {"_id": "gf3", "name": "Pack Tactics", "type": "feat", "system": {"description": {"value": "Advantage on attacks."}}},
        ]
        goblin = make_v9_actor(
            "npc_goblin", "Goblin Boss", actor_type="npc",
            abilities={"str": 10, "dex": 14, "con": 10, "int": 10, "wis": 8, "cha": 8},
            ac_flat=15, ac_calc="natural", hp_value=21, hp_max=21, cr="1",
            items=goblin_items,
            extra_details={"type": {"value": "humanoid"}, "alignment": "Neutral Evil"},
        )
        goblin["data"]["traits"] = {"size": "sm"}
        zero_hp_npc = make_v9_actor("npc_zero", "Ghostly Prop", actor_type="npc", hp_value=0, hp_max=0, ac_flat=10)

        tok_v_inact = make_v9_token("tk_v_inact", "Valen", actor_id="pc_valen", x=100, y=100)
        tok_v_inact["actorLink"] = True
        sc_inactive = make_v9_scene("sc_inactive", "Tavern", active=False, tokens=[tok_v_inact])

        tok_v_act = make_v9_token("tk_v_act", "Valen", actor_id="pc_valen", x=200, y=200)
        tok_v_act["actorLink"] = True
        tok_gob_override = make_v9_token("tk_gob_defeated", "Dead Goblin", actor_id="npc_goblin", x=300, y=200)
        tok_gob_override["actorData"] = {"data": {"attributes": {"hp": {"value": 0, "temp": 2}}}}
        sc_active = make_v9_scene(
            "sc_active", "Dungeon", active=True,
            tokens=[
                tok_v_act,
                make_v9_token("tk_gob_alive", "Goblin Boss", actor_id="npc_goblin", x=400, y=200),
                tok_gob_override,
                make_v9_token("tk_zero", "Ghostly Prop", actor_id="npc_zero", x=500, y=200),
                make_v9_token("tk_dangling", "Mystery Token", actor_id="unlinked_dangling_id", x=600, y=200),
            ],
        )
        v9_dir = fixtures_dir / "v9_case"
        build_v9_world(
            v9_dir,
            world_json=make_v9_world_json(name="v9_sync", title="V9 Sync", system="dnd5e"),
            scenes=[sc_inactive, sc_active],
            actors=[valen, unplaced_pc, goblin, zero_hp_npc],
            assets={"assets/valen.png": png_bytes},
        )
        v9_zip = pack_world_zip(v9_dir, fixtures_dir / "v9_case.zip", depth=1, root_name="v9_case")

        # Case B: v14 LevelDB with !actors.items! and !scenes.tokens.delta! overrides
        v14_dir = fixtures_dir / "v14_case"
        lyra_doc = {
            "_id": "pc_lyra",
            "name": "Lyra",
            "type": "character",
            "system": {
                "abilities": {"str": {"value": 8}, "dex": {"value": 14}, "con": {"value": 12}, "int": {"value": 18}, "wis": {"value": 12}, "cha": {"value": 10}},
                "attributes": {"hp": {"value": 22, "max": 22, "temp": 0}, "ac": {"flat": 12, "calc": "flat"}, "spellcasting": "int"},
                "details": {"level": 3, "race": "Elf", "background": "Sage"},
                "skills": {"arc": {"value": 2}},
                "spells": {"spell1": {"value": 4, "max": 4}, "spell2": {"value": 2, "max": 2}},
            },
            "prototypeToken": {"width": 1, "height": 1, "actorLink": True, "disposition": 1},
            "items": [
                {"_id": "it1", "name": "Wizard", "type": "class", "system": {"levels": 3, "hitDice": "d6"}},
                {"_id": "it2", "name": "Fireball", "type": "spell", "system": {"level": 3, "preparation": {"mode": "prepared", "prepared": True}, "description": {"value": "<p>Boom</p>"}}},
            ],
        }
        orc_doc = {
            "_id": "npc_orc",
            "name": "Orc Warrior",
            "type": "npc",
            "system": {
                "abilities": {"str": {"value": 16}, "dex": {"value": 12}, "con": {"value": 16}, "int": {"value": 7}, "wis": {"value": 11}, "cha": {"value": 10}},
                "attributes": {"hp": {"value": 15, "max": 15, "temp": 0}, "ac": {"flat": 13, "calc": "natural"}},
                "details": {"cr": "1/2", "type": {"value": "humanoid"}},
                "traits": {"size": "med"},
            },
            "prototypeToken": {"width": 1, "height": 1, "actorLink": False, "disposition": -1},
        }
        v14_sc = make_v9_scene(
            "sc1", "Keep", active=True, width=2000, height=2000, grid=100,
            tokens=[
                {"_id": "tk_lyra", "name": "Lyra", "actorId": "pc_lyra", "x": 100, "y": 100, "width": 1, "height": 1, "actorLink": True, "disposition": 1},
                {"_id": "tk_orc", "name": "Orc Elite", "actorId": "npc_orc", "x": 300, "y": 100, "width": 1, "height": 1, "actorLink": False, "disposition": -1},
            ],
        )
        delta_val_bytes = json.dumps({"_id": "d1", "system": {"attributes": {"hp": {"value": 12, "max": 25, "temp": 4}, "ac": {"flat": 16}}}}).encode("utf-8")
        build_v14_world(
            v14_dir,
            world_json=make_v14_world_json(world_id="v14_sync", title="V14 Sync", system="dnd5e"),
            scenes=[v14_sc],
            actors=[lyra_doc, orc_doc],
            scene_wal_ops=[(100, [("put", b"!scenes.tokens.delta!sc1.tk_orc", delta_val_bytes)])],
        )

        # Case C: > 64 PCs (66 placed + 4 unplaced) + oversized 50 KiB PC descriptions
        many_pcs = []
        many_tokens = []
        huge_desc = "<p>" + ("Arcane lore detail. " * 2600) + "</p>"
        for i in range(66):
            aid = f"pc_{i:03d}"
            items = [{"_id": f"sp_{i}", "name": f"Spell {i}", "type": "spell", "system": {"level": 1, "description": {"value": huge_desc if i == 0 else "Short"}}}] if i == 0 else []
            many_pcs.append(make_v9_actor(aid, f"Hero_{i:03d}", actor_type="character", hp_value=12, hp_max=12, level=1, items=items))
            tok_m = make_v9_token(f"tk_{i:03d}", f"Hero_{i:03d}", actor_id=aid, x=100 * (i % 10), y=100 * (i // 10))
            tok_m["actorLink"] = True
            many_tokens.append(tok_m)
        for j in range(4):
            many_pcs.append(make_v9_actor(f"pc_unp_{j}", f"UnplacedHero_{j}", actor_type="character", hp_value=10, hp_max=10, level=1))
        cap_dir = fixtures_dir / "cap64_case"
        build_v9_world(
            cap_dir,
            world_json=make_v9_world_json(name="cap64", title="Cap 64", system="dnd5e"),
            scenes=[make_v9_scene("sc_cap", "Arena", active=True, tokens=many_tokens)],
            actors=many_pcs,
        )

        # Case F: Non-D&D system ("pf2e") guard
        pf2e_dir = fixtures_dir / "pf2e_guard_case"
        tok_pfc = make_v9_token("tk_pfc", "Kyra", actor_id="pf_pc", x=100, y=100)
        tok_pfc["actorLink"] = True
        build_v9_world(
            pf2e_dir,
            world_json=make_v9_world_json(name="pf2e_guard", title="PF2e Guard", system="pf2e"),
            scenes=[make_v9_scene("sc_pf", "Abomination", active=True, tokens=[
                tok_pfc,
                make_v9_token("tk_pfm", "Mitflit", actor_id="pf_npc", x=200, y=100),
            ])],
            actors=[
                make_v9_actor("pf_pc", "Kyra", actor_type="character", hp_value=30, hp_max=30, level=2),
                make_v9_actor("pf_npc", "Mitflit", actor_type="npc", hp_value=10, hp_max=10, ac_flat=15, cr="0.25"),
            ],
        )

        # Case G (Regression): 320-weapon & 700-weapon PCs (uses + long desc + [[]]) + multiclass hit_dice + multi-armor
        armory_dir = fixtures_dir / "weapons_budget_case"
        armory_320_items = [
            {"_id": "mc_f", "name": "Fighter", "type": "class", "system": {"levels": 5, "hitDice": "d10"}},
            {"_id": "mc_w", "name": "Wizard", "type": "class", "system": {"levels": 2, "hitDice": "d6"}},
            {"_id": "eq_a1", "name": "Chain Mail", "type": "equipment", "system": {"equipped": True, "armor": {"type": "heavy", "value": 16, "dex": 0}}},
            {"_id": "eq_a2", "name": "Leather Armor", "type": "equipment", "system": {"equipped": True, "armor": {"type": "light", "value": 11}}},
            {"_id": "eq_s1", "name": "Shield", "type": "equipment", "system": {"equipped": True, "armor": {"type": "shield", "value": 2}}},
            {"_id": "eq_s2", "name": "Buckler", "type": "equipment", "system": {"equipped": True, "armor": {"type": "shield", "value": 1}}},
        ]
        for wi in range(320):
            armory_320_items.append({
                "_id": f"w320_{wi}",
                "name": f"Runeblade_{wi:03d}",
                "type": "weapon",
                "system": {
                    "equipped": True,
                    "proficient": True,
                    "actionType": "mwak",
                    "attackBonus": 1,
                    "damage": {"parts": [[] if wi == 0 else ["1d8+3", "slashing"]]},
                    "uses": {"value": 1, "max": 2, "per": "sr"},
                    "description": {"value": "<p>Enchanted dwarven steel blade forged in Avernus. " * 6 + "</p>"},
                },
            })
        armory_700_items = []
        for wi in range(700):
            armory_700_items.append({
                "_id": f"w700_{wi}",
                "name": f"ArsenalSpear_{wi:03d}",
                "type": "weapon",
                "system": {
                    "equipped": True,
                    "proficient": True,
                    "actionType": "mwak",
                    "damage": {"parts": [["1d6+2", "piercing"]]},
                    "uses": {"value": 1, "max": 1, "per": "lr"},
                    "description": {"value": "<p>Forged spear with long inscription. " * 4 + "</p>"},
                },
            })
        armory_mob_items = [
            {"_id": "mw0", "name": "Broken Claw", "type": "weapon", "system": {"actionType": "mwak", "damage": {"parts": [[]]}, "description": {"value": "Empty inner array guard."}}},
        ]
        tok_a320 = make_v9_token("tk_a320", "ArmoryHero320", actor_id="pc_a320", x=100, y=100)
        tok_a320["actorLink"] = True
        tok_a700 = make_v9_token("tk_a700", "ArmoryHero700", actor_id="pc_a700", x=200, y=100)
        tok_a700["actorLink"] = True
        build_v9_world(
            armory_dir,
            world_json=make_v9_world_json(name="armory", title="Armory", system="dnd5e"),
            scenes=[make_v9_scene("sc_arm", "Forge", active=True, tokens=[
                tok_a320,
                tok_a700,
                make_v9_token("tk_edmg", "EmptyDmgMob", actor_id="npc_edmg", x=300, y=100),
            ])],
            actors=[
                make_v9_actor("pc_a320", "ArmoryHero320", actor_type="character", hp_value=50, hp_max=50, level=7, items=armory_320_items),
                make_v9_actor("pc_a700", "ArmoryHero700", actor_type="character", hp_value=40, hp_max=40, level=5, items=armory_700_items),
                make_v9_actor("npc_edmg", "EmptyDmgMob", actor_type="npc", hp_value=18, hp_max=18, ac_flat=12, items=armory_mob_items),
            ],
        )

        # Case H (Regression): v14 inline "delta": {} + !scenes.tokens.delta! WAL override + string-encoded vitals + calc:"default"
        str_v14_dir = fixtures_dir / "v14_empty_delta_strings_case"
        str_pc_doc = {
            "_id": "pc_str",
            "name": "StringPC",
            "type": "character",
            "system": {
                "abilities": {"str": {"value": "14"}, "dex": {"value": "14"}, "con": {"value": "12"}, "int": {"value": "10"}, "wis": {"value": "10"}, "cha": {"value": "10"}},
                "attributes": {"hp": {"value": "25", "max": "40", "temp": "2"}, "ac": {"flat": "17", "calc": "flat"}},
                "details": {"level": "4"},
            },
            "prototypeToken": {"width": 1, "height": 1, "actorLink": True, "disposition": 1},
            "items": [
                {"_id": "it_ovf_cls", "name": "Fighter", "type": "class", "system": {"levels": 4, "hitDice": "d9999999999999999999999999"}},
            ],
        }
        str_npc_doc = {
            "_id": "npc_base_str",
            "name": "BaseStringMob",
            "type": "npc",
            "system": {
                "abilities": {"str": {"value": 12}, "dex": {"value": 10}, "con": {"value": 12}, "int": {"value": 10}, "wis": {"value": 10}, "cha": {"value": 10}},
                "attributes": {"hp": {"value": "30", "max": "42", "temp": "0"}, "ac": {"flat": "15", "calc": "flat"}},
                "details": {"cr": "2", "type": {"value": "humanoid"}},
                "traits": {"size": "med"},
            },
            "prototypeToken": {"width": 1, "height": 1, "actorLink": False, "disposition": -1},
        }
        str_sc = make_v9_scene(
            "sc1", "Vault", active=True, width=2000, height=2000, grid=100,
            tokens=[
                {"_id": "tk_str_pc", "name": "StringPC", "actorId": "pc_str", "x": 100, "y": 100, "width": 1, "height": 1, "actorLink": True, "disposition": 1},
                {"_id": "tk_sub_empty", "name": "SublevelEmptyInline", "actorId": "npc_base_str", "x": 200, "y": 100, "width": 1, "height": 1, "actorLink": False, "disposition": -1, "delta": {}},
                {"_id": "tk_str_delta", "name": "StringDeltaMob", "actorId": "npc_base_str", "x": 300, "y": 100, "width": 1, "height": 1, "actorLink": False, "disposition": -1, "delta": {"system": {"attributes": {"hp": {"value": "7", "max": "22", "temp": "3"}, "ac": {"value": "16"}}}}},
                {"_id": "tk_calc_def", "name": "CalcDefaultMob", "actorId": "npc_base_str", "x": 400, "y": 100, "width": 1, "height": 1, "actorLink": False, "disposition": -1, "delta": {"system": {"attributes": {"ac": {"calc": "default", "flat": 10, "value": "18"}}}}},
            ],
        )
        empty_sub_delta = json.dumps({"_id": "d0", "system": {"attributes": {"hp": {"value": 5, "max": 20, "temp": 4}, "ac": {"override": 19}}}}).encode("utf-8")
        build_v14_world(
            str_v14_dir,
            world_json=make_v14_world_json(world_id="v14_str_sync", title="V14 String & Empty Delta", system="dnd5e"),
            scenes=[str_sc],
            actors=[str_pc_doc, str_npc_doc],
            scene_wal_ops=[(100, [("put", b"!scenes.tokens.delta!sc1.tk_sub_empty.d0", empty_sub_delta)])],
        )

        # Case I (Regression): v9 string-encoded actorData override
        str_v9_dir = fixtures_dir / "v9_str_actordata_case"
        tok_v9_str = make_v9_token("tk_v9_str", "StringV9Mob", actor_id="npc_v9_base", x=100, y=100)
        tok_v9_str["actorLink"] = False
        tok_v9_str["actorData"] = {"data": {"attributes": {"hp": {"value": "7", "max": "22", "temp": "3"}, "ac": {"flat": "16", "calc": "flat"}}}}
        build_v9_world(
            str_v9_dir,
            world_json=make_v9_world_json(name="v9_str", title="V9 String", system="dnd5e"),
            scenes=[make_v9_scene("sc_v9s", "Crypt", active=True, tokens=[tok_v9_str])],
            actors=[make_v9_actor("npc_v9_base", "BaseMob", actor_type="npc", hp_value=30, hp_max=30, ac_flat=14)],
        )

        cases = [
            {"id": "v9_full", "path": str(v9_zip), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "v9_full.bin")},
            {"id": "v14_ldb", "path": str(v14_dir / "world.json"), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "v14_ldb.bin")},
            {"id": "cap64", "path": str(cap_dir / "world.json"), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "cap64.bin")},
            {"id": "no_chars", "path": str(v9_zip), "options": {"import_characters": False, "skip_missing_assets": True}},
            {"id": "no_monsters", "path": str(v9_zip), "options": {"import_monsters": False, "skip_missing_assets": True}},
            {"id": "standalone_actors", "path": str(v9_zip), "options": {"import_scenes": False, "skip_missing_assets": True}},
            {"id": "pf2e_guard", "path": str(pf2e_dir / "world.json"), "options": {"skip_missing_assets": True}},
            {"id": "weapons_budget", "path": str(armory_dir / "world.json"), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "weapons_budget.bin")},
            {"id": "v14_empty_delta_strings", "path": str(str_v14_dir / "world.json"), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "v14_empty_delta_strings.bin")},
            {"id": "v9_str_actordata", "path": str(str_v9_dir / "world.json"), "options": {"skip_missing_assets": True}},
        ]

        cls.bgdia_zip = resolve_bgdia_zip_path()
        if cls.bgdia_zip is not None and cls.bgdia_zip.is_file():
            cases.append({
                "id": "bgdia_zip",
                "path": str(cls.bgdia_zip),
                "options": {"skip_missing_assets": True},
                "bin_out": str(bins_dir / "bgdia_zip.bin"),
            })
            cases.append({
                "id": "bgdia_standalone",
                "path": str(cls.bgdia_zip),
                "options": {"import_scenes": False, "skip_missing_assets": True},
            })

        cfg_path = cls.run_dir / "probe_cfg.json"
        out_path = cls.run_dir / "probe_out.json"
        write_json_file(cfg_path, {"cases": cases})

        isolated_env = cls.run_dir / "isolated_env"
        isolated_env.mkdir(parents=True, exist_ok=True)
        godot_log = cls.run_dir / "godot.log"
        env = dict(os.environ)
        env["APPDATA"] = str(isolated_env)
        env["LOCALAPPDATA"] = str(isolated_env)
        env["TEMP"] = str(isolated_env)
        env["TMP"] = str(isolated_env)
        env["GODOT_SILENCE_ROOT_WARNING"] = "1"

        proc = subprocess.run(
            [
                str(godot_bin), "--headless", "--quit",
                "--path", str(probe_dir),
                "--log-file", str(godot_log),
                "--script", "res://probe.gd",
                "--", f"--cfg={cfg_path}", f"--out={out_path}",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        log_text = godot_log.read_text(encoding="utf-8", errors="replace") if godot_log.is_file() else ""
        log_errors = analyze_godot_logs(log_text, proc.stdout, proc.stderr)
        if proc.returncode != 0 or log_errors:
            redacted = redact_bgdia_path(
                f"rc={proc.returncode} errors={log_errors}\nstdout={proc.stdout[-800:]}\nstderr={proc.stderr[-800:]}",
                bgdia_zip_path=cls.bgdia_zip,
            )
            raise AssertionError(f"M1 sync import probe failed:\n{redacted}")

        parsed = json.loads(out_path.read_text(encoding="utf-8"))
        if not parsed.get("ok"):
            raise AssertionError(f"M1 sync probe returned failure: {parsed}")
        cls.results = parsed["results"]

        # Validate generated world binaries directly against staged <FUS_REPO_DIR> schemas
        fus_repo_dir = cfg.resolve_fus_repo_dir()
        if fus_repo_dir is not None and (fus_repo_dir / "project.godot").is_file():
            def _exec_fn(cmd, cwd, child_env, timeout_s):
                p = subprocess.run(
                    cmd, cwd=cwd, env=child_env, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=timeout_s,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return p.returncode, p.stdout, p.stderr, False

            stage_dir = _stage_fus_repo_readonly(
                fus_repo_dir, cfg.cache_dir, godot_exe=godot_bin, env=env, exec_fn=_exec_fn, timeout_seconds=120
            )
            fus_probe = cls.run_dir / "fus_schema_probe.gd"
            fus_probe.write_bytes(_FUS_SCHEMA_PROBE_GD.encode("utf-8"))
            fus_bins = [
                {"id": bid, "bin_path": str(bins_dir / f"{bid}.bin")}
                for bid in ("v9_full", "v14_ldb", "cap64", "weapons_budget", "v14_empty_delta_strings")
                if (bins_dir / f"{bid}.bin").is_file()
            ]
            if (bins_dir / "bgdia_zip.bin").is_file():
                fus_bins.append({"id": "bgdia_zip", "bin_path": str(bins_dir / "bgdia_zip.bin")})
            fus_cfg = cls.run_dir / "fus_cfg.json"
            fus_out = cls.run_dir / "fus_out.json"
            write_json_file(fus_cfg, {"bins": fus_bins})
            fus_log = cls.run_dir / "fus_godot.log"
            p2 = subprocess.run(
                [
                    str(godot_bin), "--headless", "--quit",
                    "--path", str(stage_dir),
                    "--log-file", str(fus_log),
                    "--script", str(fus_probe.resolve()),
                    "--", f"--cfg={fus_cfg}", f"--out={fus_out}",
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=env, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            flog_text = fus_log.read_text(encoding="utf-8", errors="replace") if fus_log.is_file() else ""
            flog_errors = analyze_godot_logs(flog_text, p2.stdout, p2.stderr)
            if p2.returncode != 0 or flog_errors:
                raise AssertionError(f"FUS schema probe failed: rc={p2.returncode} errors={flog_errors}\n{p2.stderr[-800:]}")
            cls.fus_schema_results = json.loads(fus_out.read_text(encoding="utf-8")).get("results", {})

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.run_dir is not None and cls.run_dir.exists():
            for _ in range(5):
                shutil.rmtree(cls.run_dir, ignore_errors=True)
                if not cls.run_dir.exists():
                    break
                time.sleep(0.05)

    def test_v9_character_sheet_statblock_and_stat_bubbles(self) -> None:
        r = self.results["v9_full"]
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["roundtrip_ok"])
        self.assertTrue(r["has_dnd_character_sheet"])
        self.assertEqual(r["sheet_version"], 1)
        self.assertEqual(r["sheet_schema_version"], 1)
        self.assertEqual(r["cards_count"], 2)
        self.assertLessEqual(r["max_card_bytes"], 35 * 1024)

        valen = r["cards"]["Valen"]
        self.assertTrue(valen["key_is_string"])
        self.assertEqual(valen["schema_version"], 2)
        self.assertEqual(valen["owner"], "host")
        self.assertIs(valen["access"], True)
        self.assertEqual(valen["visibility"], "owners")
        self.assertRegex(valen["card_id"], r"^[0-9a-f]{32}$")
        self.assertRegex(valen["entity_uid"], r"^[0-9a-f]{32}$")
        self.assertTrue(valen["portrait_ref"].startswith("asset://"))
        self.assertEqual(valen["race"]["name"], "Human")
        self.assertEqual(valen["classes"][0]["name"], "Fighter")
        self.assertEqual(valen["classes"][0]["subclass"], "Battle Master")
        self.assertEqual(valen["classes"][0]["level"], 5)
        self.assertEqual(valen["total_level"]["base"], 5)
        self.assertEqual(valen["proficiency_bonus"]["base"], 3)
        self.assertTrue(valen["abilities"]["str"]["save"]["proficient"])
        self.assertEqual(valen["abilities"]["str"]["save"]["bonus"]["base"], 6)
        self.assertEqual(len(valen["skills"]), 18)
        self.assertEqual([(s["name"], s["ability"]) for s in valen["skills"]], EXPECTED_STANDARD_SKILLS)
        skill_by_name = {s["name"]: s for s in valen["skills"]}
        self.assertEqual(skill_by_name["运动"]["proficiency"], "proficient")
        self.assertEqual(skill_by_name["察觉"]["proficiency"], "expertise")
        self.assertEqual(valen["combat"]["ac"]["base"], 18)
        self.assertEqual(valen["combat"]["hp"], {"current": 38, "max": 44, "temp": 5})
        self.assertIs(valen["combat"]["hp_locked"], True)
        self.assertEqual(valen["combat"]["hit_dice"], {"current": 4, "max": 5, "die_size": 10})
        self.assertEqual(valen["combat"]["armor"]["name"], "Chain Mail")
        self.assertEqual(valen["combat"]["shield"]["name"], "Shield")
        self.assertEqual(valen["combat"]["weapons"][0]["name"], "Longsword")
        self.assertEqual(valen["spellcasting"]["spells"][0]["name"], "Magic Missile")
        self.assertEqual(valen["spellcasting"]["spell_slots"]["1"], {"current": 2, "max": 3})
        self.assertEqual(valen["features"]["class_features"][0]["name"], "Second Wind")
        self.assertEqual(valen["special_resources"][0]["name"], "Second Wind")
        self.assertEqual(valen["inventory"]["currency"]["gp"], 50)
        self.assertEqual(valen["background"]["background_name"], "Soldier")

        # Verify Valen entity_uid matches active Dungeon token (not inactive Tavern token)
        dungeon_valen = [u for u in r["units"] if u["display_name"] == "Valen"]
        self.assertEqual(len(dungeon_valen), 2)
        self.assertEqual(valen["entity_uid"], dungeon_valen[1]["id"])
        # Mutual exclusion: PC never receives monster_statblock
        for dv in dungeon_valen:
            self.assertEqual(dv["monster_statblock"], {})
            self.assertEqual(set(dv["stat_bubble"]["state"].keys()), EXPECTED_BUBBLE_KEYS)
            self.assertIs(dv["stat_bubble"]["state"]["auto_bridge"], True)

        # Unplaced PC has entity_uid == ""
        self.assertEqual(r["cards"]["Elara"]["entity_uid"], "")

        # Alive Goblin Boss vs Defeated Dead Goblin (actorData override value=0, temp=2)
        gobs = [u for u in r["units"] if u["display_name"] in ("Goblin Boss", "Dead Goblin")]
        self.assertEqual(len(gobs), 2)
        for g in gobs:
            sb = g["monster_statblock"]
            self.assertIs(sb["parked"], True)
            self.assertFalse(sb["has_manual"])
            self.assertTrue(sb["ac_is_int"] and sb["hp_cur_is_int"] and sb["hp_max_is_int"] and sb["hp_temp_is_int"])
            self.assertTrue(sb["cr_num_is_float"] and sb["hp_locked_is_bool"] and sb["statblock_locked_is_bool"])
            self.assertEqual(set(sb["state"].keys()), EXPECTED_STATBLOCK_KEYS)
            self.assertEqual(sb["state"]["size_cat"], "Small")
            self.assertEqual(len(sb["state"]["actions"]), 1)
            self.assertEqual(len(sb["state"]["bonus_actions"]), 1)
            self.assertEqual(len(sb["state"]["reactions"]), 1)
            self.assertEqual(len(sb["state"]["traits"]), 1)
        dead_gob = [u for u in gobs if u["display_name"] == "Dead Goblin"][0]
        self.assertEqual(dead_gob["stat_bubble"]["state"]["hp_cur"], 0)
        self.assertEqual(dead_gob["stat_bubble"]["state"]["hp_max"], 21)
        self.assertEqual(dead_gob["stat_bubble"]["state"]["shield"], 2)
        self.assertEqual(dead_gob["monster_statblock"]["state"]["hp_cur"], 0)
        self.assertEqual(dead_gob["monster_statblock"]["state"]["hp_temp"], 2)

        # hp_max == 0 and dangling actor_missing skip stat_bubble & monster_statblock
        for skip_name in ("Ghostly Prop", "Mystery Token"):
            u = [x for x in r["units"] if x["display_name"] == skip_name][0]
            self.assertEqual(u["monster_statblock"], {})
            self.assertEqual(u["stat_bubble"], {})

        # Warning guidance must be safe against tier3_combinations forbidden tokens
        self.assertTrue(any("D&D 角色卡" in w for w in r["warnings"]))
        for w in r["warnings"]:
            for tok in FORBIDDEN_WARNING_TOKENS:
                self.assertNotIn(tok, w.lower(), f"Forbidden warning token {tok!r} in {w!r}")

    def test_v14_leveldb_items_and_token_delta_overrides(self) -> None:
        r = self.results["v14_ldb"]
        self.assertTrue(r["ok"], r)
        lyra = r["cards"]["Lyra"]
        self.assertEqual(lyra["total_level"]["base"], 3)
        self.assertEqual(lyra["spellcasting"]["spells"][0]["name"], "Fireball")
        orc = [u for u in r["units"] if u["display_name"] == "Orc Elite"][0]
        self.assertEqual(orc["stat_bubble"]["state"]["hp_cur"], 12)
        self.assertEqual(orc["stat_bubble"]["state"]["hp_max"], 25)
        self.assertEqual(orc["stat_bubble"]["state"]["shield"], 4)
        self.assertEqual(orc["stat_bubble"]["state"]["ac"], 16)
        self.assertEqual(orc["monster_statblock"]["state"]["hp_cur"], 12)
        self.assertEqual(orc["monster_statblock"]["state"]["hp_max"], 25)
        self.assertEqual(orc["monster_statblock"]["state"]["ac"], 16)

    def test_max_64_cards_cap_and_35k_compaction(self) -> None:
        r = self.results["cap64"]
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["cards_count"], 64)
        self.assertLessEqual(r["max_card_bytes"], 35 * 1024)
        self.assertLessEqual(r["sheet_entry_bytes"], 6 * 1024 * 1024)
        # Placed heroes prioritized; unplaced heroes dropped
        for j in range(4):
            self.assertNotIn(f"UnplacedHero_{j}", r["cards"])
        self.assertTrue(any("64" in w for w in r["warnings"]))

    def test_toggles_standalone_and_pf2e_guard(self) -> None:
        self.assertFalse(self.results["no_chars"]["has_dnd_character_sheet"])
        no_m = self.results["no_monsters"]
        self.assertTrue(no_m["has_dnd_character_sheet"])
        for u in no_m["units"]:
            self.assertEqual(u["monster_statblock"], {})

        st = self.results["standalone_actors"]
        self.assertTrue(st["has_dnd_character_sheet"])
        self.assertRegex(st["cards"]["Valen"]["entity_uid"], r"^[0-9a-f]{32}$")
        self.assertTrue(any(u["monster_statblock"] != {} for u in st["units"] if u["display_name"] == "Goblin Boss"))

        pf = self.results["pf2e_guard"]
        self.assertTrue(pf["ok"], pf)
        self.assertFalse(pf["has_dnd_character_sheet"])
        self.assertTrue(any("「属性气泡」" in w for w in pf["warnings"]), pf["warnings"])
        for w in pf["warnings"]:
            self.assertNotIn("「D&D 角色卡」", w)
            self.assertNotIn("「怪物图鉴」", w)
        for u in pf["units"]:
            self.assertEqual(u["monster_statblock"], {})
            if u["stat_bubble"]:
                self.assertIs(u["stat_bubble"]["state"]["auto_bridge"], False)

    def test_weapons_320_700_budget_multiclass_and_multi_armor_regression(self) -> None:
        r = self.results["weapons_budget"]
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["roundtrip_ok"])
        self.assertEqual(r["cards_count"], 2)
        self.assertLessEqual(r["max_card_bytes"], 35 * 1024)

        c320 = r["cards"]["ArmoryHero320"]
        c700 = r["cards"]["ArmoryHero700"]
        self.assertLessEqual(c320["card_bytes"], 35 * 1024)
        self.assertLessEqual(c700["card_bytes"], 35 * 1024)
        self.assertEqual(c320["combat"]["hit_dice"]["die_size"], 10)
        self.assertEqual(c320["combat"]["armor"]["name"], "Chain Mail")
        self.assertEqual(c320["combat"]["shield"]["name"], "Shield")

        mob = [u for u in r["units"] if u["display_name"] == "EmptyDmgMob"][0]
        self.assertEqual(mob["monster_statblock"]["state"]["actions"][0]["damage_dice"], "")

        if "weapons_budget" in self.fus_schema_results:
            fs = self.fus_schema_results["weapons_budget"]
            self.assertTrue(fs["dnd_feature_prepare_ok"], fs)
            self.assertEqual(fs["cards_valid"], 2)
            self.assertEqual(fs["cards_bytes_ok"], 2)

    def test_v14_empty_inline_delta_and_string_vitals_regression(self) -> None:
        r = self.results["v14_empty_delta_strings"]
        self.assertTrue(r["ok"], r)
        spc = r["cards"]["StringPC"]
        self.assertEqual(spc["combat"]["hp"], {"current": 25, "max": 40, "temp": 2})
        self.assertEqual(spc["combat"]["ac"]["base"], 17)
        self.assertEqual(spc["combat"]["hit_dice"]["die_size"], 8)

        ovf = self.results["_int64_overflow_checks"]
        self.assertEqual(ovf["ovf_pos_str"], "-9999")
        self.assertEqual(ovf["ovf_neg_str"], "-9999")
        self.assertEqual(ovf["ovf_i64_plus1"], "-9999")
        self.assertEqual(ovf["ovf_i64_minus1"], "-9999")
        self.assertIs(ovf["exact_i64_max_ok"], True)
        self.assertIs(ovf["exact_i64_min_ok"], True)
        self.assertEqual(ovf["core_major_ovf"], 0)
        self.assertEqual(ovf["core_major_valid"], 13)

        by_name = {u["display_name"]: u for u in r["units"]}
        sub_empty = by_name["SublevelEmptyInline"]
        self.assertEqual(sub_empty["stat_bubble"]["state"]["hp_cur"], 5)
        self.assertEqual(sub_empty["stat_bubble"]["state"]["hp_max"], 20)
        self.assertEqual(sub_empty["stat_bubble"]["state"]["shield"], 4)
        self.assertEqual(sub_empty["stat_bubble"]["state"]["ac"], 19)
        self.assertEqual(sub_empty["monster_statblock"]["state"]["hp_cur"], 5)
        self.assertEqual(sub_empty["monster_statblock"]["state"]["hp_max"], 20)
        self.assertEqual(sub_empty["monster_statblock"]["state"]["hp_temp"], 4)
        self.assertEqual(sub_empty["monster_statblock"]["state"]["ac"], 19)

        str_delta = by_name["StringDeltaMob"]
        self.assertEqual(str_delta["stat_bubble"]["state"]["hp_cur"], 7)
        self.assertEqual(str_delta["stat_bubble"]["state"]["hp_max"], 22)
        self.assertEqual(str_delta["stat_bubble"]["state"]["shield"], 3)
        self.assertEqual(str_delta["stat_bubble"]["state"]["ac"], 16)
        self.assertEqual(str_delta["monster_statblock"]["state"]["hp_cur"], 7)
        self.assertEqual(str_delta["monster_statblock"]["state"]["hp_max"], 22)
        self.assertEqual(str_delta["monster_statblock"]["state"]["hp_temp"], 3)
        self.assertEqual(str_delta["monster_statblock"]["state"]["ac"], 16)

        calc_def = by_name["CalcDefaultMob"]
        self.assertEqual(calc_def["stat_bubble"]["state"]["hp_cur"], 30)
        self.assertEqual(calc_def["stat_bubble"]["state"]["hp_max"], 42)
        self.assertEqual(calc_def["stat_bubble"]["state"]["ac"], 18)
        self.assertEqual(calc_def["monster_statblock"]["state"]["ac"], 18)

        r_v9 = self.results["v9_str_actordata"]
        self.assertTrue(r_v9["ok"], r_v9)
        v9_mob = r_v9["units"][0]
        self.assertEqual(v9_mob["stat_bubble"]["state"]["hp_cur"], 7)
        self.assertEqual(v9_mob["stat_bubble"]["state"]["hp_max"], 22)
        self.assertEqual(v9_mob["stat_bubble"]["state"]["shield"], 3)
        self.assertEqual(v9_mob["stat_bubble"]["state"]["ac"], 16)

    def test_bgdia_zip_regression_and_fus_host_schemas(self) -> None:
        if "bgdia_zip" in self.results:
            b = self.results["bgdia_zip"]
            self.assertTrue(b["ok"], b)
            self.assertTrue(b["roundtrip_ok"])
            self.assertLessEqual(len(b["warnings"]), 100)
            self.assertLessEqual(len("\n".join(b["warnings"])), 7000)
            for w in b["warnings"]:
                for tok in FORBIDDEN_WARNING_TOKENS:
                    self.assertNotIn(tok, w.lower(), f"Forbidden token {tok!r} in bgdia warning {w!r}")

            by_name = {}
            for u in b["units"]:
                by_name.setdefault(u["display_name"], []).append(u)
            self.assertIn("Fist of Bane", by_name)
            fob = by_name["Fist of Bane"][0]
            self.assertEqual(fob["monster_statblock"]["state"]["size_cat"], "Medium")
            self.assertEqual(fob["monster_statblock"]["state"]["hp_max"], 22)

            self.assertIn("Skeleton", by_name)
            self.assertEqual(by_name["Skeleton"][0]["monster_statblock"]["state"]["ac"], 13)

            # Dead Traveler actorData override (value: 0)
            self.assertIn("Dead Traveler", by_name)
            dt = by_name["Dead Traveler"][0]
            self.assertEqual(dt["stat_bubble"]["state"]["hp_cur"], 0)
            self.assertEqual(dt["monster_statblock"]["state"]["hp_cur"], 0)

            # Warhorse actorData override (value: 19, temp: None)
            self.assertIn("Warhorse", by_name)
            wh = by_name["Warhorse"][0]
            self.assertEqual(wh["stat_bubble"]["state"]["hp_cur"], 19)
            self.assertEqual(wh["monster_statblock"]["state"]["hp_cur"], 19)

            # Standalone bgdia actors places Demon Grinder (Gargantuan, ac=19, hp_max=200)
            if "bgdia_standalone" in self.results:
                bs = self.results["bgdia_standalone"]
                bs_names = {u["display_name"]: u for u in bs["units"]}
                self.assertIn("Demon Grinder", bs_names)
                dg = bs_names["Demon Grinder"]
                self.assertEqual(dg["monster_statblock"]["state"]["size_cat"], "Gargantuan")
                self.assertEqual(dg["monster_statblock"]["state"]["ac"], 19)
                self.assertEqual(dg["monster_statblock"]["state"]["hp_max"], 200)

        for bid, res in self.fus_schema_results.items():
            self.assertTrue(res["dnd_feature_prepare_ok"], f"{bid}: prepare_module_state failed: {res.get('dnd_feature_prepare_reason')}")
            self.assertEqual(res["cards_valid"], res["cards_checked"], f"{bid}: invalid card_schema")
            self.assertEqual(res["cards_bytes_ok"], res["cards_checked"], f"{bid}: >35KiB card")
            self.assertEqual(res["cards_values_ok"], res["cards_checked"], f"{bid}: Values.is_data card fail")
            self.assertEqual(res["monsters_valid"], res["monsters_checked"], f"{bid}: invalid monster_schema")
            self.assertEqual(res["bubbles_valid"], res["bubbles_checked"], f"{bid}: invalid comp_stat_bubble")


if __name__ == "__main__":
    unittest.main()
