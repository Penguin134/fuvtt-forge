"""Unit & Integration Tests for Milestone M2 (PF2e Adventure/World Import & Base HP Support).

Covers:
1. `TestFvttPf2eStaticHygiene`: UTF-8 no BOM, LF-only, `extends RefCounted`, no `class_name`/`preload(`/
   cross-file `load(` in `src/`/`JSON.parse_string`/local paths across `mods/fvtt-world-importer/` and
   `test_fvtt_pf2e.py`.
2. `TestFvttPf2eWithGodot`: Headless Godot execution of `entry.gd` (`inspect_import` + `prepare_import`):
   - Synthetic PF2e `module.json` Adventure (unpacked dir, depth-0 `.zip`, depth-1 `.zip`)
   - Multi-Adventure NeDB `packs/` merging + deduplication, `packs: []` clean failure
   - `modules/<id>/` & `modules/<root_name>/` UTF-8 `%20`/`%27` local asset resolution vs external module warning
   - PF2e `character`, `npc`, `token.delta` inline & LevelDB `!scenes.tokens.delta!` overrides
   - `Honor Guard` (`205/185`), `Broken Automaton` (`-10/40 -> 0/40`), `Cosmic Overlord` (`150000/150000, ac=120 -> 99999/99`),
     `Bare Slime` (`ac=null -> ac=0, show_ac=False`), int64 overflow vitals, `hazard` (`70/70` vs `0/0`),
     `loot` (`entity_type="object"`, no unit/bubble/statblock, skipped standalone & entity-library)
   - Distance-limited walls (`sight=30, light=30, door=0` -> `"wall"`, not `"window"`)
   - Standalone PF2e (`import_scenes=False`), zero `dnd_character_sheet`/`comp_monster_statblock.gd`,
     guidance warning (`「属性气泡」` only, zero forbidden substrings)
   - D&D v9 `ac.value` non-regression (`calc: "default", value: 10` + Chain Mail + Shield -> `ac == 18`; Skeleton -> `13`)
   - Live `<FUS_REPO_DIR>` `CompStatBubble.accepts_state()` & `Values.is_data()` check when configured
   - Optional real `pf2e-ap204-stage-fright_V13.0.0_FVTT13.344-13_CLEAN.7z` integration (skips if absent).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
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
    make_armor_item,
    make_png_bytes,
    make_tile,
    make_v14_world_json,
    make_v9_actor,
    make_v9_scene,
    make_v9_token,
    make_v9_world_json,
    make_wall,
    make_webp_bytes,
    pack_world_zip,
    write_json_file,
    write_leveldb_collection,
    write_nedb_file,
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

EXPECTED_BUBBLE_KEYS = {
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
}

EXPECTED_INSPECT_COUNT_KEYS = {
    "records",
    "images",
    "selected_images",
    "maps",
    "characters",
    "objects",
    "text",
    "drawings",
    "walls",
    "doors",
    "hidden",
    "unsupported",
}


def _resolve_real_pf2e_7z() -> Path | None:
    env_val = os.environ.get("FUVTT_PF2E_7Z", "").strip()
    if not env_val:
        try:
            cfg = load_config(_WORKSPACE_ROOT)
            env_val = str(cfg.raw_env.get("FUVTT_PF2E_7Z", "")).strip()
        except Exception:
            env_val = ""
    if env_val:
        p = Path(env_val).expanduser()
        return p if p.is_file() else None
    try:
        dl = Path.home() / "Downloads" / "pf2e-ap204-stage-fright_V13.0.0_FVTT13.344-13_CLEAN.7z"
        if dl.is_file():
            return dl
    except (OSError, RuntimeError):
        pass
    return None


def _make_pf2e_module_json(
    module_id: str = "pf2e-synth-mod",
    title: str = "PF2e Synth Adventure",
    *,
    system: str = "pf2e",
    version: str = "13.0.0",
    core_verified: str = "13",
    core_minimum: str = "13.344",
    packs: list[dict] | None = None,
) -> dict:
    if packs is None:
        packs = [
            {"name": "items", "path": "packs/items", "system": system, "type": "Item"},
            {"name": "adventures", "path": "packs/adventures", "system": system, "type": "Adventure"},
        ]
    return {
        "id": module_id,
        "title": title,
        "version": version,
        "compatibility": {"minimum": core_minimum, "verified": core_verified, "maximum": "13"},
        "relationships": {
            "systems": [
                {
                    "id": system,
                    "type": "system",
                    "compatibility": {"minimum": "7.1.0", "verified": "7.1.0"},
                }
            ]
        },
        "packs": packs,
    }


def _make_pf2e_actor(
    actor_id: str,
    name: str,
    *,
    actor_type: str = "npc",
    hp_value: object = 20,
    hp_max: object = 20,
    hp_temp: object = 0,
    ac_value: object = 15,
    level: int = 2,
    abilities: dict | None = None,
    speed: dict | None = None,
    perception: dict | None = None,
    img: str = "",
) -> dict:
    if abilities is None:
        abilities = {
            "str": {"mod": 3},
            "dex": {"mod": 2},
            "con": {"mod": 2},
            "int": {"mod": 0},
            "wis": {"mod": 1},
            "cha": {"mod": 0},
        }
    attrs: dict = {
        "hp": {"value": hp_value, "max": hp_max, "temp": hp_temp},
        "ac": {"value": ac_value} if ac_value is not None else None,
    }
    if speed is not None:
        attrs["speed"] = speed
    sys_obj: dict = {
        "abilities": abilities,
        "attributes": attrs,
        "details": {"level": {"value": level}},
    }
    if perception is not None:
        sys_obj["perception"] = perception
    return {
        "_id": actor_id,
        "name": name,
        "type": actor_type,
        "img": img,
        "prototypeToken": {
            "name": name,
            "width": 1,
            "height": 1,
            "actorLink": actor_type == "character",
            "disposition": 1 if actor_type == "character" else (0 if actor_type in ("hazard", "loot") else -1),
            "texture": {"src": img},
        },
        "items": [],
        "system": sys_obj,
    }


def _make_pf2e_scene(
    scene_id: str,
    name: str,
    *,
    active: bool = True,
    background_src: str = "",
    tokens: list[dict] | None = None,
    walls: list[dict] | None = None,
    tiles: list[dict] | None = None,
) -> dict:
    return {
        "_id": scene_id,
        "name": name,
        "active": active,
        "width": 2000,
        "height": 1500,
        "padding": 0.0,
        "shiftX": 0,
        "shiftY": 0,
        "grid": {"type": 1, "size": 100, "distance": 5, "units": "ft"},
        "background": {"src": background_src},
        "foreground": "",
        "tokens": tokens or [],
        "walls": walls or [],
        "lights": [],
        "tiles": tiles or [],
        "notes": [],
        "drawings": [],
    }


def _write_pf2e_ldb_module(
    mod_dir: Path,
    *,
    module_json: dict,
    adventure_id: str = "adv01",
    scenes: list[dict] | None = None,
    actors: list[dict] | None = None,
    folders: list[dict] | None = None,
    assets: dict[str, bytes] | None = None,
    pack_name: str = "adventures",
) -> Path:
    mod_dir.mkdir(parents=True, exist_ok=True)
    mj_path = write_json_file(mod_dir / "module.json", module_json)
    adv_doc = {
        "_id": adventure_id,
        "name": module_json.get("title", "Adventure"),
        "scenes": scenes or [],
        "actors": actors or [],
        "folders": folders or [],
    }
    key = f"!adventures!{adventure_id}".encode("utf-8")
    payload = json.dumps(adv_doc, ensure_ascii=False).encode("utf-8")
    write_leveldb_collection(mod_dir / "packs" / pack_name, ldb_records=[(key, 1, 1, payload)])
    for rel, raw in (assets or {}).items():
        p = mod_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
    return mj_path


_PF2E_PROBE_GD = r'''extends SceneTree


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

	var catalog: Dictionary = world.get("catalog", {}) as Dictionary
	var floors: Array = catalog.get("floors", []) as Array
	var mods: Dictionary = world.get("modules", {}) as Dictionary
	var entries: Dictionary = mods.get("entries", {}) as Dictionary
	var imp_state: Dictionary = (entries.get("fvtt_world_importer", {}) as Dictionary).get("state", {}) as Dictionary
	var world_meta: Dictionary = imp_state.get("world", {}) as Dictionary
	var imp_actors: Array = imp_state.get("actors", []) as Array

	var ents_raw: Array = (world.get("entity_state", {}) as Dictionary).get("entities", []) as Array
	var units: Array = []
	var objects: Array = []
	var walls: Array = []
	var bubble_count: int = 0
	var statblock_count: int = 0
	for e_v: Variant in ents_raw:
		if not (e_v is Dictionary):
			continue
		var ent: Dictionary = e_v as Dictionary
		var etype: String = str(ent.get("entity_type", ""))
		var dname: String = str(ent.get("display_name", ""))
		var comps: Array = ent.get("components", []) as Array
		var okind: String = ""
		if not comps.is_empty() and comps[0] is Dictionary:
			var c0s: Variant = (comps[0] as Dictionary).get("state", null)
			if c0s is Dictionary and (c0s as Dictionary).get("vector_drawing", null) is Dictionary:
				var vd: Dictionary = (c0s as Dictionary)["vector_drawing"] as Dictionary
				if vd.get("source", null) is Dictionary:
					okind = str((vd["source"] as Dictionary).get("kind", ""))
		if not okind.is_empty() or etype == "obstacle" or etype in ["wall", "door", "window"]:
			walls.append({"entity_type": etype, "obstacle_kind": okind, "display_name": dname})
		elif etype == "unit":
			var bb_comp: Dictionary = {}
			var sb_comp: Dictionary = {}
			for c_v: Variant in comps:
				if not (c_v is Dictionary):
					continue
				var cd: Dictionary = c_v as Dictionary
				var sp: String = str(cd.get("script", ""))
				if sp == "res://modules/stat_bubbles/comp_stat_bubble.gd":
					bubble_count += 1
					bb_comp = {"parked": bool(cd.get("parked", false)), "has_manual": cd.has("manual"), "state": cd.get("state", {})}
				elif sp == "res://modules/monster_compendium/comp_monster_statblock.gd":
					statblock_count += 1
					sb_comp = {"parked": bool(cd.get("parked", false)), "has_manual": cd.has("manual"), "state": cd.get("state", {})}
			units.append({
				"id": str(ent.get("id", "")),
				"display_name": dname,
				"stat_bubble": bb_comp,
				"monster_statblock": sb_comp,
			})
		elif etype == "object":
			var has_unit_comp: bool = false
			var has_bb_comp: bool = false
			var has_sb_comp: bool = false
			for c2_v: Variant in comps:
				if not (c2_v is Dictionary):
					continue
				var sp2: String = str((c2_v as Dictionary).get("script", ""))
				if sp2.ends_with("comp_unit.gd"):
					has_unit_comp = true
				elif sp2 == "res://modules/stat_bubbles/comp_stat_bubble.gd":
					has_bb_comp = true
				elif sp2 == "res://modules/monster_compendium/comp_monster_statblock.gd":
					has_sb_comp = true
			objects.append({
				"display_name": dname,
				"selectable": ent.get("selectable_in_select_mode", null),
				"has_unit_comp": has_unit_comp,
				"has_bb_comp": has_bb_comp,
				"has_sb_comp": has_sb_comp,
			})

	var max_entry_bytes: int = 0
	for ek: Variant in entries.keys():
		var eb: int = var_to_bytes(entries[ek]).size()
		if eb > max_entry_bytes:
			max_entry_bytes = eb

	return {
		"roundtrip_ok": roundtrip_ok,
		"world_bytes": raw_bytes.size(),
		"modules_bytes": var_to_bytes(mods).size(),
		"max_entry_bytes": max_entry_bytes,
		"floors_count": floors.size(),
		"has_dnd_character_sheet": entries.has("dnd_character_sheet"),
		"world_meta": world_meta,
		"archived_actors_count": imp_actors.size(),
		"units": units,
		"objects": objects,
		"walls": walls,
		"bubble_count": bubble_count,
		"statblock_count": statblock_count,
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
	jf.close()
	var cfg: Dictionary = j.data as Dictionary

	var entry_scr: Script = load("res://mods/fvtt-world-importer/entry.gd") as Script
	var entry: RefCounted = entry_scr.new()

	var results: Dictionary = {}
	for case_v: Variant in (cfg.get("cases", []) as Array):
		var c: Dictionary = case_v as Dictionary
		var cid: String = str(c["id"])
		var opts: Dictionary = c.get("options", {}) as Dictionary
		var run_inspect: bool = bool(c.get("run_inspect", true))
		var run_prepare: bool = bool(c.get("run_prepare", true))

		var ins_res: Dictionary = {}
		if run_inspect:
			var h_ins := MockHostBridge.new()
			h_ins.file = str(c["path"])
			ins_res = entry.inspect_import(str(c["path"]), opts, h_ins)

		var prep_out: Dictionary = {}
		if run_prepare:
			var h_prep := MockHostBridge.new()
			h_prep.file = str(c["path"])
			var prep: Dictionary = entry.prepare_import(str(c["path"]), opts, h_prep)
			if bool(prep.get("ok", false)):
				prep_out = _summarize_world(prep["world"] as Dictionary, h_prep.warnings, str(c.get("bin_out", "")))
				prep_out["ok"] = true
			else:
				prep_out = {"ok": false, "reason": str(prep.get("reason", "unknown")), "warnings": h_prep.warnings}

		results[cid] = {"inspect": ins_res, "prepare": prep_out}

	var src_scr: Script = load("res://mods/fvtt-world-importer/src/fvtt_source.gd") as Script
	var norm_scr: Script = load("res://mods/fvtt-world-importer/src/fvtt_normalizer.gd") as Script
	var dummy_src = src_scr.new()
	var dummy_norm = norm_scr.new()
	var norm_res: Dictionary = dummy_norm.normalize(
		{"id": "pf-norm", "title": "PF Norm", "system": "pf2e"},
		{
			"scenes": {"ok": false, "docs": [], "warnings": []},
			"actors": {
				"ok": true,
				"docs": [
					{
						"_id": "pc1", "name": "Hero", "type": "character",
						"system": {
							"abilities": {"str": {"mod": 4}, "dex": {"mod": 2}},
							"attributes": {"hp": {"value": 30, "max": 30}, "ac": {"value": 21}, "speed": {"value": 25, "otherSpeeds": [{"type": "fly", "value": 40}]}},
							"details": {"level": {"value": 5}},
							"perception": {"mod": 11, "senses": [{"type": "darkvision"}]},
						},
					}
				],
				"warnings": [],
			},
			"folders": {"ok": false, "docs": [], "warnings": []},
		},
		dummy_src,
		{"manifest_kind": "module"},
		null
	)
	results["_norm_unit"] = norm_res

	var lib_row_checks: Dictionary = {}
	var mapper_scr: Script = load("res://mods/fvtt-world-importer/src/fuvtt_mapper.gd") as Script
	var mapper_probe: RefCounted = mapper_scr.new()
	var pf_npc_row: Dictionary = mapper_probe._build_actor_library_unit_row(
		"pf_lib_w",
		{"id": "pf_n1", "name": "PF Lib Orc", "actor_type": "npc", "hp_value": 24, "hp_max": 24, "ac": 18, "has_hp": true, "has_ac": true},
		"row_pf_n1",
		"PF Lib Orc",
		"",
		"",
		Vector2(64, 64),
		true,
		""
	)
	var pf_ents: Array = ((pf_npc_row.get("record", {}) as Dictionary).get("snapshot", {}) as Dictionary).get("entities", []) as Array
	var pf_comps: Array = (pf_ents[0] as Dictionary).get("components", []) as Array if not pf_ents.is_empty() else []
	var pf_row_bb: Dictionary = {}
	var pf_row_has_sb: bool = false
	for pc_v: Variant in pf_comps:
		if pc_v is Dictionary:
			var pcd: Dictionary = pc_v as Dictionary
			var psp: String = str(pcd.get("script", ""))
			if psp.ends_with("comp_stat_bubble.gd"):
				pf_row_bb = pcd.get("state", {}) as Dictionary
			elif psp.ends_with("monster_statblock.gd"):
				pf_row_has_sb = true
	lib_row_checks["pf2e_bubble"] = pf_row_bb
	lib_row_checks["pf2e_has_statblock"] = pf_row_has_sb
	results["_lib_row_checks"] = lib_row_checks

	var out_f: FileAccess = FileAccess.open(out_path, FileAccess.WRITE)
	out_f.store_string(JSON.stringify({"ok": true, "results": results}))
	out_f.close()
	quit(0)
'''


_FUS_BUBBLE_PROBE_GD = r'''extends SceneTree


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

	var StatBubbleComp: Script = load("res://modules/stat_bubbles/comp_stat_bubble.gd") as Script
	var Values: Script = load("res://scenes/entities/state_value.gd") as Script
	var bb_inst = StatBubbleComp.new()

	var out: Dictionary = {}
	for b_v: Variant in (cfg.get("bins", []) as Array):
		var b: Dictionary = b_v as Dictionary
		var bid: String = str(b["id"])
		var bf: FileAccess = FileAccess.open(str(b["bin_path"]), FileAccess.READ)
		var world: Dictionary = bytes_to_var(bf.get_buffer(bf.get_length())) as Dictionary
		bf.close()
		var checked: int = 0
		var valid: int = 0
		for e_v: Variant in ((world.get("entity_state", {}) as Dictionary).get("entities", []) as Array):
			if not (e_v is Dictionary):
				continue
			for c_v: Variant in ((e_v as Dictionary).get("components", []) as Array):
				if not (c_v is Dictionary):
					continue
				var comp: Dictionary = c_v as Dictionary
				if str(comp.get("script", "")) == "res://modules/stat_bubbles/comp_stat_bubble.gd":
					checked += 1
					var st: Dictionary = comp.get("state", {}) as Dictionary
					if Values.is_data(st) and bb_inst.accepts_state(st) and bb_inst.apply_state(st):
						valid += 1
		out[bid] = {"checked": checked, "valid": valid}

	bb_inst.free()

	var out_f: FileAccess = FileAccess.open(out_path, FileAccess.WRITE)
	out_f.store_string(JSON.stringify({"ok": true, "results": out}))
	out_f.close()
	quit(0)
'''


class TestFvttPf2eStaticHygiene(unittest.TestCase):
    """Static hygiene for `mods/fvtt-world-importer/` and `test_fvtt_pf2e.py`."""

    def test_gd_and_test_hygiene(self) -> None:
        local_pat = (
            r"(?i)(?:[a-z]:\\\\Us" + r"ers\\\\|[a-z]:/Us" + r"ers/|/Us" + r"ers/|/ho" + r"me/|AppDa" + r"ta[/\\\\]Local)"
        )
        gd_files = [MOD_DIR / "entry.gd", *sorted(SRC_DIR.glob("*.gd"))]
        for fpath in gd_files:
            raw = fpath.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{fpath.name} must not have UTF-8 BOM")
            self.assertNotIn(b"\r", raw, f"{fpath.name} must use LF-only line endings")
            text = raw.decode("utf-8")
            self.assertTrue(text.startswith("extends RefCounted\n"), f"{fpath.name} must extend RefCounted")
            self.assertNotRegex(text, r"(?m)^\s*class_name\b", f"{fpath.name} must not declare class_name")
            self.assertNotIn("preload(", text, f"{fpath.name} must not call preload()")
            self.assertNotIn("JSON.parse_string", text, f"{fpath.name} must not call JSON.parse_string")
            self.assertNotRegex(
                text,
                local_pat,
                f"{fpath.name} must not contain machine-local paths",
            )
            if fpath.parent == SRC_DIR:
                self.assertNotIn("load(", text, f"{fpath.name} must not call cross-file load()")

        self_raw = Path(__file__).read_bytes()
        self.assertFalse(self_raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", self_raw)
        self_text = self_raw.decode("utf-8")
        self.assertNotRegex(self_text, local_pat)


class TestFvttPf2eWithGodot(unittest.TestCase):
    """Integration tests for PF2e Adventure/World import, HP bubbles, and D&D v9 AC non-regression."""

    run_dir: Path | None = None
    results: dict = {}
    fus_results: dict = {}
    has_real_7z: bool = False

    @classmethod
    def setUpClass(cls) -> None:
        cfg = load_config(_WORKSPACE_ROOT)
        godot_bin = cfg.godot_bin
        if godot_bin is None or not godot_bin.is_file():
            raise unittest.SkipTest("GODOT_BIN not configured in .env.local; skipping headless Godot tests")

        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        cls.run_dir = TEST_TMP_ROOT / f"fvtt_pf2e_{uuid.uuid4().hex[:10]}"
        probe_dir = cls.run_dir / "probe_proj"
        probe_dir.mkdir(parents=True, exist_ok=True)
        (probe_dir / "project.godot").write_bytes(
            b'config_version=5\n\n[application]\nconfig/name="fvtt_pf2e_test"\n'
        )
        shutil.copytree(MOD_DIR, probe_dir / "mods" / "fvtt-world-importer")
        shutil.copytree(SDK_DIR, probe_dir / "shared" / "sdk" / "fu_sdk")
        (probe_dir / "probe.gd").write_bytes(_PF2E_PROBE_GD.encode("utf-8"))

        fixtures_dir = cls.run_dir / "fixtures"
        fixtures_dir.mkdir(parents=True, exist_ok=True)
        bins_dir = cls.run_dir / "bins"
        bins_dir.mkdir(parents=True, exist_ok=True)

        png = make_png_bytes(4, 4)
        webp = make_webp_bytes()
        # Inject a Photoshop PSAI metadata chunk after the VP8L chunk inside RIFF WEBP
        psai_chunk = b"PSAI" + (4).to_bytes(4, "little") + b"\x00\x01\x02\x03"
        riff_body = webp[8:] + psai_chunk
        webp_psai = b"RIFF" + len(riff_body).to_bytes(4, "little") + riff_body

        # 1. Synthetic PF2e Adventure module (unpacked + depth 0/1 zip)
        synth_dir = fixtures_dir / "pf2e_synth_src"
        pkg = "pf2e-synth-mod"
        actors_synth = [
            _make_pf2e_actor(
                "pf_pc",
                "Valeros",
                actor_type="character",
                hp_value=52,
                hp_max=64,
                hp_temp=8,
                ac_value=22,
                level=5,
                speed={"value": 30, "otherSpeeds": [{"type": "fly", "value": 20}]},
                perception={"mod": 11, "senses": [{"type": "darkvision"}]},
                img=f"modules/{pkg}/assets/hero%27s%20tok.png",
            ),
            _make_pf2e_actor("pf_hg", "Honor Guard", actor_type="npc", hp_value=205, hp_max=185, ac_value=27, level=12),
            _make_pf2e_actor("pf_ba", "Broken Automaton", actor_type="npc", hp_value=-10, hp_max=40, ac_value=15, level=3),
            _make_pf2e_actor("pf_co", "Cosmic Overlord", actor_type="npc", hp_value=150000, hp_max=150000, ac_value=120, level=25),
            _make_pf2e_actor("pf_bs", "Bare Slime", actor_type="npc", hp_value=30, hp_max=30, ac_value=None, speed=None),
            _make_pf2e_actor(
                "pf_ovf",
                "Overflow Giant",
                actor_type="npc",
                hp_value="99999999999999999999999",
                hp_max="120",
                ac_value="24",
                level=10,
            ),
            _make_pf2e_actor("pf_dg", "Delta Goblin", actor_type="npc", hp_value=30, hp_max=30, ac_value=16, level=2),
            _make_pf2e_actor("pf_mp", "Mocking Puppets", actor_type="hazard", hp_value=70, hp_max=70, ac_value=30, level=6),
            _make_pf2e_actor("pf_tr", "Thunderclap Rune", actor_type="hazard", hp_value=0, hp_max=0, ac_value=0, level=5),
            _make_pf2e_actor("pf_lt", "Props Chest", actor_type="loot", hp_value=0, hp_max=0, ac_value=0),
        ]
        delta_goblin_tok = {
            "_id": "tk_dg",
            "name": "Delta Goblin",
            "actorId": "pf_dg",
            "actorLink": False,
            "x": 700,
            "y": 200,
            "width": 1,
            "height": 1,
            "disposition": -1,
            "delta": {"system": {"attributes": {"hp": {"value": 12, "temp": 4}, "ac": {"value": 19}}}},
        }
        ext_tok = {
            "_id": "tk_ext",
            "name": "External Ring",
            "actorId": "pf_hg",
            "actorLink": False,
            "x": 800,
            "y": 200,
            "width": 1,
            "height": 1,
            "img": "modules/other-external-mod/assets/ring.webp",
        }
        tokens_synth = [
            {"_id": "tk_pc", "name": "Valeros", "actorId": "pf_pc", "actorLink": True, "x": 100, "y": 200, "width": 1, "height": 1, "disposition": 1},
            {"_id": "tk_hg", "name": "Honor Guard", "actorId": "pf_hg", "actorLink": False, "x": 200, "y": 200, "width": 1, "height": 1},
            {"_id": "tk_ba", "name": "Broken Automaton", "actorId": "pf_ba", "actorLink": False, "x": 300, "y": 200, "width": 1, "height": 1},
            {"_id": "tk_co", "name": "Cosmic Overlord", "actorId": "pf_co", "actorLink": False, "x": 400, "y": 200, "width": 1, "height": 1},
            {"_id": "tk_bs", "name": "Bare Slime", "actorId": "pf_bs", "actorLink": False, "x": 500, "y": 200, "width": 1, "height": 1},
            {"_id": "tk_ovf", "name": "Overflow Giant", "actorId": "pf_ovf", "actorLink": False, "x": 600, "y": 200, "width": 1, "height": 1},
            delta_goblin_tok,
            {"_id": "tk_mp", "name": "Mocking Puppets", "actorId": "pf_mp", "actorLink": False, "x": 900, "y": 200, "width": 1, "height": 1},
            {"_id": "tk_tr", "name": "Thunderclap Rune", "actorId": "pf_tr", "actorLink": False, "x": 1000, "y": 200, "width": 1, "height": 1},
            {"_id": "tk_lt", "name": "Props Chest", "actorId": "pf_lt", "actorLink": False, "x": 1100, "y": 200, "width": 1, "height": 1},
            ext_tok,
        ]
        walls_synth = [
            make_wall("w_prox", [0, 0, 400, 0], sight=30, light=30, sound=None, door=0),  # type: ignore[arg-type]
            make_wall("w_door", [400, 0, 500, 0], door=1),
        ]
        synth_mj = _write_pf2e_ldb_module(
            synth_dir,
            module_json=_make_pf2e_module_json(module_id=pkg, title="PF2e Synth Adventure"),
            scenes=[
                _make_pf2e_scene(
                    "sc1",
                    "Main Stage",
                    background_src=f"modules/{pkg}/assets/stage%20bg.webp",
                    tokens=tokens_synth,
                    walls=walls_synth,
                    tiles=[make_tile("tl1", f"modules/{pkg}/assets/stage%20bg.webp")],
                )
            ],
            actors=actors_synth,
            assets={
                "assets/stage bg.webp": webp_psai,
                "assets/hero's tok.png": png,
            },
        )
        synth_zip0 = pack_world_zip(synth_dir, fixtures_dir / "pf2e_synth_d0.zip", depth=0)
        synth_zip1 = pack_world_zip(synth_dir, fixtures_dir / "pf2e_synth_d1.zip", depth=1, root_name=pkg)

        # 2. Multi-Adventure NeDB module
        nedb_dir = fixtures_dir / "pf2e_nedb_multi"
        nedb_mj = write_json_file(
            nedb_dir / "module.json",
            _make_pf2e_module_json(
                module_id="pf2e-nedb-multi",
                title="NeDB Multi Adv",
                packs=[
                    {"name": "adv1", "path": "packs/adv_one.db", "system": "pf2e", "type": "Adventure"},
                    {"name": "adv2", "path": "packs/adv_two", "system": "pf2e", "type": "Adventure"},
                ],
            ),
        )
        write_nedb_file(
            nedb_dir / "packs" / "adv_one.db",
            [{
                "_id": "a1",
                "name": "Part 1",
                "scenes": [_make_pf2e_scene("sc_a1", "Act 1", tokens=[{"_id": "t1", "name": "Bandit", "actorId": "act_bandit", "x": 100, "y": 100, "width": 1, "height": 1}])],
                "actors": [_make_pf2e_actor("act_bandit", "Bandit", hp_value=18, hp_max=18, ac_value=16)],
                "folders": [{"_id": "f1", "name": "Shared"}],
            }],
        )
        write_nedb_file(
            nedb_dir / "packs" / "adv_two.db",
            [{
                "_id": "a2",
                "name": "Part 2",
                "scenes": [_make_pf2e_scene("sc_a2", "Act 2", active=False, tokens=[{"_id": "t2", "name": "Boss", "actorId": "act_boss", "x": 200, "y": 200, "width": 1, "height": 1}])],
                "actors": [
                    _make_pf2e_actor("act_bandit", "Bandit Dup", hp_value=99, hp_max=99, ac_value=99),
                    _make_pf2e_actor("act_boss", "Boss", hp_value=80, hp_max=80, ac_value=23),
                ],
                "folders": [{"_id": "f1", "name": "Shared"}, {"_id": "f2", "name": "Act2"}],
            }],
        )

        # 3. PF2e world.json with LevelDB !scenes.tokens.delta! sublevel override
        pf_world_dir = fixtures_dir / "pf2e_world_ldb"
        pf_w_delta = json.dumps({"_id": "d_pf", "system": {"attributes": {"hp": {"value": 14, "max": 45, "temp": 5}, "ac": {"value": 21}}}}).encode("utf-8")
        build_v14_world(
            pf_world_dir,
            world_json=make_v14_world_json(world_id="pf2e_w_ldb", title="PF2e World LDB", system="pf2e", system_version="7.1.0"),
            scenes=[
                _make_pf2e_scene(
                    "sc_w",
                    "Arena",
                    tokens=[
                        {"_id": "tk_sub", "name": "Sublevel Orc", "actorId": "pf_orc", "actorLink": False, "x": 200, "y": 200, "width": 1, "height": 1, "delta": {}},
                        {
                            "_id": "tk_dangling",
                            "name": "Dangling PF2e HP",
                            "actorId": "missing_actor_id",
                            "actorLink": False,
                            "x": 300,
                            "y": 200,
                            "width": 1,
                            "height": 1,
                            "delta": {"system": {"attributes": {"hp": {"value": 20, "max": 20}}}},
                        },
                    ],
                )
            ],
            actors=[_make_pf2e_actor("pf_orc", "Orc Warrior", hp_value=30, hp_max=30, ac_value=17)],
            scene_wal_ops=[(10, [("put", b"!scenes.tokens.delta!sc_w.tk_sub.d_pf", pf_w_delta)])],
        )

        # 4. Empty-packs module.json (must fail cleanly)
        nopacks_dir = fixtures_dir / "pf2e_nopacks"
        nopacks_mj = write_json_file(
            nopacks_dir / "module.json",
            _make_pf2e_module_json(module_id="pf2e-empty", packs=[]),
        )

        # 5. D&D v9 ac.value non-regression guard (Fist of Bane calc=default value=10 + Chain Mail + Shield -> 18)
        dnd_v9_dir = fixtures_dir / "dnd_v9_ac_guard"
        # 5b. R-2 PF2e PC & familiar lacking persisted hp.max (hp.max omitted/0 while hp.value > 0)
        pf_r2_dir = fixtures_dir / "pf2e_r2_hp_fallback"
        ezren_missing_max = _make_pf2e_actor("pf_ez", "Ezren MissingMax", actor_type="character", hp_value=28, hp_max=0, ac_value=17, level=2)
        del ezren_missing_max["system"]["attributes"]["hp"]["max"]
        seoni_calc_max = _make_pf2e_actor("pf_seo", "Seoni AncestryMax", actor_type="character", hp_value=18, hp_max=0, ac_value=16, level=2, abilities={"str": {"mod": 0}, "dex": {"mod": 2}, "con": {"mod": 1}, "int": {"mod": 1}, "wis": {"mod": 0}, "cha": {"mod": 4}})
        seoni_calc_max["items"] = [
            {"_id": "anc1", "name": "Human", "type": "ancestry", "system": {"hp": 8}},
            {"_id": "cls1", "name": "Sorcerer", "type": "class", "system": {"hp": 6}},
        ]
        owl_familiar = _make_pf2e_actor("pf_fam", "Owl Familiar", actor_type="familiar", hp_value=10, hp_max=0, ac_value=15, level=2)
        _write_pf2e_ldb_module(
            pf_r2_dir,
            module_json=_make_pf2e_module_json(module_id="pf2e-r2-hp", title="PF2e R2 HP"),
            scenes=[
                _make_pf2e_scene(
                    "sc_r2",
                    "Study",
                    tokens=[
                        {"_id": "tk_ez", "name": "Ezren MissingMax", "actorId": "pf_ez", "actorLink": True, "x": 100, "y": 100, "width": 1, "height": 1},
                        {"_id": "tk_seo", "name": "Seoni AncestryMax", "actorId": "pf_seo", "actorLink": True, "x": 200, "y": 100, "width": 1, "height": 1},
                        {"_id": "tk_fam", "name": "Owl Familiar", "actorId": "pf_fam", "actorLink": False, "x": 300, "y": 100, "width": 1, "height": 1},
                    ],
                )
            ],
            actors=[ezren_missing_max, seoni_calc_max, owl_familiar],
        )
        fist = make_v9_actor(
            "npc_fob",
            "Fist of Bane",
            actor_type="npc",
            ac_flat=None,
            ac_calc="default",
            hp_value=22,
            hp_max=22,
            abilities={"str": 16, "dex": 11, "con": 14, "int": 10, "wis": 12, "cha": 11},
            items=[
                make_armor_item("cm1", "Chain Mail", armor_type="heavy", armor_value=16, dex_cap=0, equipped=True),
                make_armor_item("sh1", "Shield", armor_type="shield", armor_value=2, dex_cap=None, equipped=True),
            ],
        )
        fist["data"]["attributes"]["ac"]["value"] = 10
        skel = make_v9_actor(
            "npc_skel",
            "Skeleton",
            actor_type="npc",
            ac_flat=None,
            ac_calc="custom",
            hp_value=13,
            hp_max=13,
            abilities={"str": 10, "dex": 14, "con": 15, "int": 6, "wis": 8, "cha": 5},
        )
        skel["data"]["attributes"]["ac"] = {
            "flat": None,
            "calc": "custom",
            "formula": "@attributes.ac.armor + @attributes.ac.dex + 1",
            "value": None,
        }
        build_v9_world(
            dnd_v9_dir,
            world_json=make_v9_world_json(name="dnd_v9_ac", title="D&D v9 AC Guard", system="dnd5e"),
            scenes=[
                make_v9_scene(
                    "sc_dnd",
                    "Guardhouse",
                    tokens=[
                        make_v9_token("tk_fob", "Fist of Bane", actor_id="npc_fob", x=200, y=200),
                        make_v9_token("tk_sk", "Skeleton", actor_id="npc_skel", x=400, y=200),
                    ],
                )
            ],
            actors=[fist, skel],
        )

        cases: list[dict] = [
            {"id": "pf2e_unpacked", "path": str(synth_mj), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "pf2e_unpacked.bin")},
            {"id": "pf2e_strict_ext", "path": str(synth_mj), "options": {"skip_missing_assets": False}, "run_inspect": False},
            {"id": "pf2e_zip_d0", "path": str(synth_zip0), "options": {"skip_missing_assets": True}},
            {"id": "pf2e_zip_d1", "path": str(synth_zip1), "options": {"skip_missing_assets": True}},
            {"id": "pf2e_nedb_multi", "path": str(nedb_mj), "options": {"skip_missing_assets": True}},
            {"id": "pf2e_standalone", "path": str(synth_mj), "options": {"import_scenes": False, "skip_missing_assets": True}, "bin_out": str(bins_dir / "pf2e_standalone.bin")},
            {"id": "pf2e_world_ldb", "path": str(pf_world_dir / "world.json"), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "pf2e_world_ldb.bin")},
            {"id": "pf2e_nopacks", "path": str(nopacks_mj), "options": {"skip_missing_assets": True}, "run_prepare": False},
            {"id": "dnd_v9_ac_guard", "path": str(dnd_v9_dir / "world.json"), "options": {"skip_missing_assets": True}},
            {"id": "pf2e_r2_hp", "path": str(pf_r2_dir / "module.json"), "options": {"skip_missing_assets": True}},
        ]

        # Optional real PF2e AP204 .7z
        real_7z = _resolve_real_pf2e_7z()
        if real_7z is not None:
            cls.has_real_7z = True
            if shutil.which("7z") or shutil.which("7zz") or Path("C:/Program Files/7-Zip/7z.exe").is_file() or shutil.which("tar"):
                cases.append({"id": "real_ap204_7z", "path": str(real_7z), "options": {"skip_missing_assets": True}})
            ap_ext_dir = cls.run_dir / "ap204_extracted"
            ap_ext_dir.mkdir(parents=True, exist_ok=True)
            tar_proc = subprocess.run(
                ["tar", "-xf", str(real_7z), "-C", str(ap_ext_dir)],
                capture_output=True, text=True, timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if tar_proc.returncode == 0:
                ap_mjson = next(ap_ext_dir.rglob("module.json"), None)
                if ap_mjson is not None:
                    ap_zip = pack_world_zip(ap_mjson.parent, cls.run_dir / "ap204_repacked.zip", depth=1, root_name=ap_mjson.parent.name)
                    cases.append({"id": "real_ap204_dir", "path": str(ap_mjson), "options": {"skip_missing_assets": True}, "bin_out": str(bins_dir / "real_ap204_dir.bin")})
                    cases.append({"id": "real_ap204_zip", "path": str(ap_zip), "options": {"skip_missing_assets": True}})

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
            env=env, timeout=240, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        log_text = godot_log.read_text(encoding="utf-8", errors="replace") if godot_log.is_file() else ""
        log_errors = analyze_godot_logs(log_text, proc.stdout, proc.stderr)
        if proc.returncode != 0 or log_errors:
            raise AssertionError(f"PF2e probe failed: rc={proc.returncode} errors={log_errors}\n{proc.stderr[-800:]}")

        parsed = json.loads(out_path.read_text(encoding="utf-8"))
        if not parsed.get("ok"):
            raise AssertionError(f"PF2e probe returned failure: {parsed}")
        cls.results = parsed["results"]

        fus_repo_dir = cfg.resolve_fus_repo_dir()
        if fus_repo_dir is not None and (fus_repo_dir / "project.godot").is_file():
            def _exec_fn(cmd, cwd=None, env=None, timeout_seconds=120):
                p = subprocess.run(
                    cmd, cwd=cwd, env=env, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=timeout_seconds,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return p.returncode, p.stdout, p.stderr, False

            stage_dir = _stage_fus_repo_readonly(
                fus_repo_dir, cfg.cache_dir, godot_exe=godot_bin, env=env, exec_fn=_exec_fn, timeout_seconds=120
            )
            fus_probe = cls.run_dir / "fus_bubble_probe.gd"
            fus_probe.write_bytes(_FUS_BUBBLE_PROBE_GD.encode("utf-8"))
            fus_bins = [
                {"id": bid, "bin_path": str(bins_dir / f"{bid}.bin")}
                for bid in ("pf2e_unpacked", "pf2e_standalone", "pf2e_world_ldb", "real_ap204_dir")
                if (bins_dir / f"{bid}.bin").is_file()
            ]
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
                raise AssertionError(f"FUS bubble probe failed: rc={p2.returncode} errors={flog_errors}\n{p2.stderr[-800:]}")
            cls.fus_results = json.loads(fus_out.read_text(encoding="utf-8")).get("results", {})

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.run_dir is not None and cls.run_dir.exists():
            for _ in range(5):
                shutil.rmtree(cls.run_dir, ignore_errors=True)
                if not cls.run_dir.exists():
                    break
                time.sleep(0.05)

    def test_synthetic_pf2e_unpacked_and_zips(self) -> None:
        for cid in ("pf2e_unpacked", "pf2e_zip_d0", "pf2e_zip_d1"):
            ins = self.results[cid]["inspect"]
            self.assertTrue(ins["ok"], f"{cid} inspect failed: {ins}")
            self.assertEqual(ins["name"], "PF2e Synth Adventure")
            self.assertEqual(set(ins["counts"].keys()), EXPECTED_INSPECT_COUNT_KEYS)
            # 1 PC (Valeros) + 8 non-loot combat/hazard units + 1 tile = 9 objects (loot excluded from objects count)
            self.assertEqual(ins["counts"]["characters"], 1)
            self.assertEqual(ins["counts"]["objects"], 9)

            prep = self.results[cid]["prepare"]
            self.assertTrue(prep["ok"], f"{cid} prepare failed: {prep}")
            self.assertTrue(prep["roundtrip_ok"])
            self.assertFalse(prep["has_dnd_character_sheet"])
            self.assertEqual(prep["statblock_count"], 0)
            self.assertEqual(prep["world_meta"]["system"], "pf2e")
            self.assertEqual(prep["world_meta"]["manifest_kind"], "module")
            self.assertEqual(prep["world_meta"]["core_version"], "13")

            by_name = {u["display_name"]: u for u in prep["units"]}
            self.assertEqual(len(by_name), 10)  # 1 PC + 6 NPCs + 2 hazards + 1 External Ring
            self.assertNotIn("Props Chest", by_name)

            # Loot placed as object without unit/bubble/statblock
            loot_objs = [o for o in prep["objects"] if o["display_name"] == "Props Chest"]
            self.assertEqual(len(loot_objs), 1)
            self.assertIs(loot_objs[0]["selectable"], False)
            self.assertFalse(loot_objs[0]["has_unit_comp"])
            self.assertFalse(loot_objs[0]["has_bb_comp"])
            self.assertFalse(loot_objs[0]["has_sb_comp"])

            # Valeros PC
            val = by_name["Valeros"]["stat_bubble"]
            self.assertIs(val["parked"], False)
            self.assertFalse(val["has_manual"])
            self.assertEqual(set(val["state"].keys()), EXPECTED_BUBBLE_KEYS)
            self.assertEqual(val["state"]["hp_cur"], 52)
            self.assertEqual(val["state"]["hp_max"], 64)
            self.assertEqual(val["state"]["shield"], 8)
            self.assertEqual(val["state"]["ac"], 22)
            self.assertIs(val["state"]["show_ac"], True)
            self.assertIs(val["state"]["auto_bridge"], False)

            # Honor Guard (205/185 preserved)
            hg = by_name["Honor Guard"]["stat_bubble"]["state"]
            self.assertEqual(hg["hp_cur"], 205)
            self.assertEqual(hg["hp_max"], 185)
            self.assertEqual(hg["ac"], 27)
            self.assertIs(hg["auto_bridge"], False)

            # Broken Automaton (-10/40 -> 0/40)
            ba = by_name["Broken Automaton"]["stat_bubble"]["state"]
            self.assertEqual(ba["hp_cur"], 0)
            self.assertEqual(ba["hp_max"], 40)

            # Cosmic Overlord (150000/150000, ac=120 -> 99999/99)
            co = by_name["Cosmic Overlord"]["stat_bubble"]["state"]
            self.assertEqual(co["hp_cur"], 99999)
            self.assertEqual(co["hp_max"], 99999)
            self.assertEqual(co["ac"], 99)

            # Bare Slime (ac=null -> 0, show_ac=False)
            bs = by_name["Bare Slime"]["stat_bubble"]["state"]
            self.assertEqual(bs["ac"], 0)
            self.assertIs(bs["show_ac"], False)

            # Overflow Giant (overflow string hp_value -> fallback to hp_max=120)
            ovf = by_name["Overflow Giant"]["stat_bubble"]["state"]
            self.assertEqual(ovf["hp_cur"], 120)
            self.assertEqual(ovf["hp_max"], 120)
            self.assertEqual(ovf["ac"], 24)

            # Delta Goblin (inline delta)
            dg = by_name["Delta Goblin"]["stat_bubble"]["state"]
            self.assertEqual(dg["hp_cur"], 12)
            self.assertEqual(dg["hp_max"], 30)
            self.assertEqual(dg["shield"], 4)
            self.assertEqual(dg["ac"], 19)

            # Hazards: Mocking Puppets (70/70) gets bubble, Thunderclap Rune (0/0) does not
            mp = by_name["Mocking Puppets"]["stat_bubble"]["state"]
            self.assertEqual(mp["hp_cur"], 70)
            self.assertEqual(mp["hp_max"], 70)
            self.assertEqual(mp["ac"], 30)
            self.assertEqual(by_name["Thunderclap Rune"]["stat_bubble"], {})

            # Distance-limited wall (sight=30, light=30, door=0) -> wall (not window)
            wall_types = [w["obstacle_kind"] for w in prep["walls"]]
            self.assertIn("wall", wall_types)
            self.assertIn("door", wall_types)
            self.assertNotIn("window", wall_types)

            # Local UTF-8 %20/%27 module assets resolved without warning; external module warned
            warns = prep["warnings"]
            self.assertFalse(any("stage" in w or "hero" in w for w in warns), warns)
            self.assertTrue(any("other-external-mod" in w for w in warns), warns)
            self.assertTrue(any("「属性气泡」" in w for w in warns), warns)
            for w in warns:
                self.assertNotIn("「D&D 角色卡」", w)
                self.assertNotIn("「怪物图鉴」", w)
                for tok in FORBIDDEN_WARNING_TOKENS:
                    self.assertNotIn(tok, w.lower(), f"Forbidden token {tok!r} in {w!r}")

        # Strict mode fails on external module ref
        strict_prep = self.results["pf2e_strict_ext"]["prepare"]
        self.assertFalse(strict_prep["ok"])
        self.assertIn("other-external-mod", strict_prep["reason"])

        # Empty packs fails cleanly
        self.assertFalse(self.results["pf2e_nopacks"]["inspect"]["ok"])

    def test_pf2e_normalizer_fields_nedb_multi_and_standalone(self) -> None:
        # Normalizer unit checks (level dict, abilities.mod, speed, perception)
        nres = self.results["_norm_unit"]
        self.assertTrue(nres["ok"], nres)
        pc = nres["model"]["actors"][0]
        self.assertEqual(pc["cr_or_level"], 5.0)
        self.assertEqual(pc["abilities"]["str"]["mod"], 4)
        self.assertEqual(pc["abilities"]["str"]["value"], 18)
        self.assertEqual(pc["speed"]["walk"], 25.0)
        self.assertEqual(pc["speed"]["fly"], 40.0)
        self.assertEqual(pc["senses"]["darkvision"], 60.0)
        self.assertEqual(pc["details_ext"]["perception_mod"], 11)

        # Multi-Adventure NeDB merge & dedup
        nedb_prep = self.results["pf2e_nedb_multi"]["prepare"]
        self.assertTrue(nedb_prep["ok"], nedb_prep)
        self.assertEqual(nedb_prep["floors_count"], 2)
        names = {u["display_name"] for u in nedb_prep["units"]}
        self.assertEqual(names, {"Bandit", "Boss"})

        # LevelDB !scenes.tokens.delta! and dangling HP token on PF2e world.json
        w_prep = self.results["pf2e_world_ldb"]["prepare"]
        self.assertTrue(w_prep["ok"], w_prep)
        w_by_name = {u["display_name"]: u for u in w_prep["units"]}
        sub_orc = w_by_name["Sublevel Orc"]["stat_bubble"]["state"]
        self.assertEqual(sub_orc["hp_cur"], 14)
        self.assertEqual(sub_orc["hp_max"], 45)
        self.assertEqual(sub_orc["shield"], 5)
        self.assertEqual(sub_orc["ac"], 21)
        self.assertIs(sub_orc["auto_bridge"], False)

        dang_pf = w_by_name["Dangling PF2e HP"]["stat_bubble"]["state"]
        self.assertEqual(dang_pf["hp_cur"], 20)
        self.assertEqual(dang_pf["hp_max"], 20)
        self.assertEqual(dang_pf["ac"], 0)
        self.assertIs(dang_pf["show_ac"], False)
        self.assertIs(dang_pf["auto_bridge"], False)

        # Standalone PF2e (import_scenes=False): loot & 0-HP hazard excluded from bubbles
        st = self.results["pf2e_standalone"]["prepare"]
        self.assertTrue(st["ok"], st)
        self.assertFalse(st["has_dnd_character_sheet"])
        self.assertEqual(st["statblock_count"], 0)
        st_by_name = {u["display_name"]: u for u in st["units"]}
        self.assertNotIn("Props Chest", st_by_name)
        self.assertEqual(st_by_name["Thunderclap Rune"]["stat_bubble"], {})
        self.assertEqual(st_by_name["Mocking Puppets"]["stat_bubble"]["state"]["hp_cur"], 70)
        self.assertEqual(st_by_name["Valeros"]["stat_bubble"]["state"]["hp_cur"], 52)

    def test_dnd_v9_ac_value_non_regression(self) -> None:
        prep = self.results["dnd_v9_ac_guard"]["prepare"]
        self.assertTrue(prep["ok"], prep)
        by_name = {u["display_name"]: u for u in prep["units"]}
        fob = by_name["Fist of Bane"]
        self.assertEqual(fob["monster_statblock"]["state"]["ac"], 18)
        self.assertEqual(fob["stat_bubble"]["state"]["ac"], 18)
        self.assertIs(fob["stat_bubble"]["state"]["auto_bridge"], True)
        skel = by_name["Skeleton"]
        self.assertEqual(skel["monster_statblock"]["state"]["ac"], 13)
        self.assertEqual(skel["stat_bubble"]["state"]["ac"], 13)

    def test_fus_host_stat_bubble_validation(self) -> None:
        for bid, res in self.fus_results.items():
            self.assertGreater(res["checked"], 0, bid)
            self.assertEqual(res["valid"], res["checked"], f"{bid}: invalid comp_stat_bubble: {res}")

    def test_pf2e_r2_missing_hp_max_and_library_unit_row(self) -> None:
        prep = self.results["pf2e_r2_hp"]["prepare"]
        self.assertTrue(prep["ok"], prep)
        self.assertFalse(prep["has_dnd_character_sheet"])
        self.assertEqual(prep["statblock_count"], 0)
        by_name = {u["display_name"]: u for u in prep["units"]}

        ez = by_name["Ezren MissingMax"]["stat_bubble"]["state"]
        self.assertEqual(ez["hp_cur"], 28)
        self.assertEqual(ez["hp_max"], 28)
        self.assertIs(ez["auto_bridge"], False)

        seo = by_name["Seoni AncestryMax"]["stat_bubble"]["state"]
        # 8 + (6 + 1) * 2 = 22
        self.assertEqual(seo["hp_cur"], 18)
        self.assertEqual(seo["hp_max"], 22)
        self.assertIs(seo["auto_bridge"], False)

        fam = by_name["Owl Familiar"]["stat_bubble"]["state"]
        self.assertEqual(fam["hp_cur"], 10)
        self.assertEqual(fam["hp_max"], 10)
        self.assertIs(fam["auto_bridge"], False)

        lr = self.results["_lib_row_checks"]
        self.assertIs(lr["pf2e_has_statblock"], False)
        self.assertEqual(lr["pf2e_bubble"]["hp_max"], 24)
        self.assertIs(lr["pf2e_bubble"]["auto_bridge"], False)

    def test_real_pf2e_ap204_archive_if_present(self) -> None:
        if not self.has_real_7z or "real_ap204_dir" not in self.results:
            self.skipTest("Real PF2e AP204 .7z not present in environment")
        case_ids = ["real_ap204_dir", "real_ap204_zip"]
        if "real_ap204_7z" in self.results:
            case_ids.append("real_ap204_7z")
        for cid in case_ids:
            ins = self.results[cid]["inspect"]
            self.assertTrue(ins["ok"], ins)
            prep = self.results[cid]["prepare"]
            self.assertTrue(prep["ok"], prep)
            self.assertEqual(prep["floors_count"], 31)
            self.assertEqual(prep["bubble_count"], 165)
            self.assertFalse(prep["has_dnd_character_sheet"])
            self.assertEqual(prep["statblock_count"], 0)
            self.assertLessEqual(prep["max_entry_bytes"], 16 * 1024 * 1024)
            self.assertLessEqual(prep["modules_bytes"], 24 * 1024 * 1024)
            self.assertLessEqual(prep["world_bytes"], 30 * 1024 * 1024)

            # 459/459 local assets resolved; zero image parse failures; only external pf2e-ap204-206-curtain-call warned
            parse_fail_warns = [w for w in prep["warnings"] if "图片解析失败" in w]
            self.assertEqual(parse_fail_warns, [], parse_fail_warns)
            missing_warns = [w for w in prep["warnings"] if "缺失本地或系统图片资源" in w]
            self.assertTrue(all("pf2e-ap204-206-curtain-call" in w for w in missing_warns), missing_warns)

            units_by_name: dict[str, list[dict]] = {}
            for u in prep["units"]:
                units_by_name.setdefault(u["display_name"], []).append(u)

            # Honor Guard (205/185 on Desert Giant token, ac=27)
            dg_list = [
                u for u in prep["units"]
                if "Desert Giant" in u["display_name"] and u["stat_bubble"]
            ]
            self.assertTrue(any(u["stat_bubble"]["state"]["hp_cur"] == 205 and u["stat_bubble"]["state"]["hp_max"] == 185 and u["stat_bubble"]["state"]["ac"] == 27 for u in dg_list), dg_list)

            # Mocking Puppets (70/70) & Cruel Welcome (66/66) & Thunderclap Rune (no bubble)
            self.assertTrue(any(u["stat_bubble"] and u["stat_bubble"]["state"]["hp_cur"] == 70 and u["stat_bubble"]["state"]["hp_max"] == 70 for u in units_by_name.get("Mocking Puppets", [])))
            self.assertTrue(any(u["stat_bubble"] and u["stat_bubble"]["state"]["hp_cur"] == 66 and u["stat_bubble"]["state"]["hp_max"] == 66 for u in units_by_name.get("Cruel Welcome", [])))
            for tr in units_by_name.get("Thunderclap Rune", []):
                self.assertEqual(tr["stat_bubble"], {})


if __name__ == "__main__":
    unittest.main()
