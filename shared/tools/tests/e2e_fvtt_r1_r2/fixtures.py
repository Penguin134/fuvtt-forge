"""R1/R2/R3 FVTT fixture builders, safe `.7z` extractor, and external archive locators.

Reuses `e2e_fvtt_importer.fixtures` for low-level image, NeDB, LevelDB/Snappy,
and ZIP builders, while adding D&D `character`/`npc`/override fixtures, FVTT
`module.json` + `packs/` Adventure fixtures, PF2e `character`/`npc`/`hazard`/`loot`
fixtures, and safe `.7z` extraction inside `ProbeSession.fixture_dir`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Mapping, Sequence
import uuid

_TOOLS_DIR = Path(__file__).resolve().parents[2]
_WORKSPACE_ROOT = _TOOLS_DIR.parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from fuvtt_devtools.env_config import WorkspaceConfig, load_config, parse_dotenv_file, redact_path  # noqa: E402
from e2e_fvtt_importer.harness import ProbeSession, TEST_TMP_ROOT  # noqa: E402

from e2e_fvtt_importer.fixtures import (  # noqa: E402
    build_v14_world,
    build_v9_world,
    decode_leveldb_collection,
    make_armor_item,
    make_folder,
    make_light,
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
    redact_bgdia_path,
    resolve_bgdia_zip_path,
    snappy_compress,
    snappy_decompress,
    write_json_file,
    write_leveldb_collection,
    write_nedb_file,
)


PF2E_AP204_FILENAME = "pf2e-ap204-stage-fright_V13.0.0_FVTT13.344-13_CLEAN.7z"
REDACTED_PF2E_7Z_PLACEHOLDER = "<FUVTT_PF2E_7Z>"


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1].strip()
    return val


def _load_env_map(workspace_root: Path | None = None, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    ws_root = workspace_root or _WORKSPACE_ROOT
    dotenv_path = ws_root / ".env.local"
    try:
        items = parse_dotenv_file(dotenv_path)
    except OSError:
        items = {}
    merged = {k: _strip_quotes(v) for k, v in items.items() if v is not None}
    src = os.environ if environ is None else environ
    for k in (
        "FUVTT_PF2E_7Z",
        "FVTT_PF2E_7Z",
        "FUVTT_BGDIA_ZIP",
        "FVTT_BGDIA_ZIP",
        "USERPROFILE",
        "LOCALAPPDATA",
    ):
        if k in src and _strip_quotes(src[k]):
            merged[k] = _strip_quotes(src[k])
    return merged


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_resolve(path: Path) -> Path | None:
    try:
        return path.resolve()
    except OSError:
        return None


def resolve_pf2e_7z_path(
    *,
    workspace_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Resolve PF2e AP204 `.7z` archive from env/`.env.local` or standard Downloads without hardcoding user paths."""
    env_map = _load_env_map(workspace_root=workspace_root, environ=environ)
    for key in ("FUVTT_PF2E_7Z", "FVTT_PF2E_7Z"):
        raw = env_map.get(key, "").strip()
        if raw:
            p = Path(raw).expanduser()
            resolved = _safe_resolve(p)
            if resolved is not None:
                return resolved

    candidates: list[Path] = []
    try:
        home = Path.home()
    except (OSError, RuntimeError):
        home = None
    if home is not None:
        candidates.append(home / "Downloads" / PF2E_AP204_FILENAME)
        uname = home.name
        if uname:
            for drive in ("C", "D"):
                candidates.append(Path(f"{drive}:/") / "Users" / uname / "Downloads" / PF2E_AP204_FILENAME)

    for cand in candidates:
        if _safe_is_file(cand):
            resolved = _safe_resolve(cand)
            if resolved is not None:
                return resolved
    return None


def resolve_bgdia_zip_path_r1_r2(
    *,
    workspace_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Resolve `bgdia.zip` from env/`.env.local`, `e2e_fvtt_importer`, or standard Foundry worlds dirs."""
    env_map = _load_env_map(workspace_root=workspace_root, environ=environ)
    for key in ("FUVTT_BGDIA_ZIP", "FVTT_BGDIA_ZIP"):
        raw = env_map.get(key, "").strip()
        if raw:
            p = Path(raw).expanduser()
            resolved = _safe_resolve(p)
            if resolved is not None:
                return resolved

    base = resolve_bgdia_zip_path(workspace_root=workspace_root, environ=environ)
    if base is not None and _safe_is_file(base):
        return base

    try:
        home = Path.home()
    except (OSError, RuntimeError):
        home = None
    if home is not None and home.name:
        uname = home.name
        for drive in ("C", "D", "E"):
            wdir = Path(f"{drive}:/") / "Users" / uname / "AppData" / "Local" / "FoundryVTT" / "Data" / "worlds"
            if not _safe_is_dir(wdir):
                continue
            direct = wdir / "bgdia.zip"
            if _safe_is_file(direct):
                resolved = _safe_resolve(direct)
                if resolved is not None:
                    return resolved
            try:
                for cand in sorted(wdir.glob("*bgdia*.zip"), key=lambda p: p.name):
                    if _safe_is_file(cand):
                        resolved = _safe_resolve(cand)
                        if resolved is not None:
                            return resolved
            except OSError:
                continue
    return None


def redact_r1_r2_path(
    text: str | Path,
    *,
    pf2e_7z_path: Path | None = None,
    bgdia_zip_path: Path | None = None,
) -> str:
    rendered = redact_bgdia_path(text, bgdia_zip_path=bgdia_zip_path)
    if pf2e_7z_path is not None:
        rendered = redact_path(rendered, pf2e_7z_path, REDACTED_PF2E_7Z_PLACEHOLDER)
    return rendered


def build_iso_workspace_config(base_dir: Path, *, base_cfg: WorkspaceConfig | None = None) -> WorkspaceConfig:
    """Create an isolated WorkspaceConfig placing build/cache inside `base_dir` (`.cache/test_tmp/`)."""
    cfg = base_cfg or load_config(_WORKSPACE_ROOT)
    build_dir = (base_dir / "iso_build").resolve()
    cache_dir = (base_dir / "iso_cache").resolve()
    build_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    return WorkspaceConfig(
        workspace_root=_WORKSPACE_ROOT.resolve(),
        mods_dir=_WORKSPACE_ROOT / "mods",
        sdk_dir=_WORKSPACE_ROOT / "shared" / "sdk" / "fu_sdk",
        build_dir=build_dir,
        cache_dir=cache_dir,
        fuvtt_install_dir=cfg.fuvtt_install_dir,
        fus_repo_dir=cfg.fus_repo_dir,
        fus_source_ref=cfg.fus_source_ref,
        godot_bin=cfg.godot_bin,
    )


class IsolatedProbeSession(ProbeSession):
    """ProbeSession whose build/cache directories live under a unique `.cache/test_tmp/` root."""

    def __init__(self, name_prefix: str = "run") -> None:
        TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        self.iso_root = (TEST_TMP_ROOT / f"{name_prefix}_iso_{stamp}_{uuid.uuid4().hex[:8]}").resolve()
        if not self.iso_root.is_relative_to(_WORKSPACE_ROOT.resolve()):
            raise RuntimeError(f"Sandbox violation: iso_root outside workspace: {self.iso_root}")
        self.iso_root.mkdir(parents=True, exist_ok=True)
        iso_cfg = build_iso_workspace_config(self.iso_root)
        super().__init__(name_prefix=name_prefix, config=iso_cfg)

    def setup(self, *, require_godot: bool = True) -> None:
        try:
            super().setup(require_godot=require_godot)
        except BaseException:
            self.cleanup()
            raise

    def cleanup(self) -> None:
        super().cleanup()
        if os.environ.get("FUVTT_E2E_KEEP_EVIDENCE") == "1":
            return
        if self.iso_root.exists():
            shutil.rmtree(self.iso_root, ignore_errors=True)


def create_isolated_probe_session(name_prefix: str) -> ProbeSession:
    """Create a ProbeSession with an isolated WorkspaceConfig under `TEST_TMP_ROOT`."""
    return IsolatedProbeSession(name_prefix=name_prefix)


def is_tar_available() -> bool:
    """Return True if Windows/POSIX `tar` (`bsdtar`) is executable."""
    try:
        proc = subprocess.run(
            ["tar", "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def extract_7z_to_dir(
    seven_z_path: Path,
    dest_dir: Path,
    *,
    timeout_seconds: int = 120,
) -> Path:
    """Safely extract a `.7z` archive into `dest_dir` via `tar -xf` and return `module.json` or `world.json`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    if not dest_resolved.is_relative_to(_WORKSPACE_ROOT.resolve()):
        raise RuntimeError(f"Sandbox violation: extract_7z_to_dir target outside workspace: {dest_resolved}")

    proc_list = subprocess.run(
        ["tar", "-tf", str(seven_z_path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc_list.returncode != 0:
        raise RuntimeError(f"tar -tf failed (code={proc_list.returncode}): {proc_list.stderr.strip()}")

    for raw_entry in proc_list.stdout.splitlines():
        entry = raw_entry.rstrip("\r\n")
        if not entry:
            continue
        if entry.startswith("/") or entry.startswith("\\"):
            raise RuntimeError(f"Unsafe absolute path in .7z archive: {entry!r}")
        if ":" in entry:
            raise RuntimeError(f"Unsafe drive/colon path in .7z archive: {entry!r}")
        parts = [p for p in entry.replace("\\", "/").split("/") if p]
        if ".." in parts:
            raise RuntimeError(f"Unsafe path traversal in .7z archive: {entry!r}")

    proc = subprocess.run(
        ["tar", "-xf", str(seven_z_path), "-C", str(dest_resolved)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"tar -xf failed (code={proc.returncode}): {proc.stderr.strip()}")

    for dirpath, dirnames, filenames in os.walk(dest_resolved, followlinks=False):
        dp = Path(dirpath)
        for name in (*dirnames, *filenames):
            entry = dp / name
            if entry.is_symlink() or os.path.islink(entry):
                raise RuntimeError(f"Unsafe symlink extracted from .7z: {entry}")
            resolved_entry = entry.resolve()
            if not resolved_entry.is_relative_to(dest_resolved):
                raise RuntimeError(f"Path traversal extracted from .7z: {resolved_entry}")

    for manifest_name in ("module.json", "world.json"):
        d0 = dest_resolved / manifest_name
        if d0.is_file():
            return d0
        d1_hits = sorted(dest_resolved.glob(f"*/{manifest_name}"), key=lambda p: p.parent.name)
        for hit in d1_hits:
            if hit.is_file():
                return hit

    raise FileNotFoundError(f"Neither module.json nor world.json found at depth 0/1 in {dest_resolved}")


# ---------------------------------------------------------------------------
# D&D 5e Character, Monster & Token Override Builders
# ---------------------------------------------------------------------------

def make_dnd_item(
    item_id: str,
    name: str,
    item_type: str,
    *,
    img: str = "",
    system_data: dict[str, Any] | None = None,
    v14: bool = True,
) -> dict[str, Any]:
    body = dict(system_data or {})
    key = "system" if v14 else "data"
    return {
        "_id": item_id,
        "name": name,
        "type": item_type,
        "img": img,
        key: body,
    }


def make_dnd_weapon_item(
    item_id: str,
    name: str,
    *,
    damage_parts: list[list[str]] | None = None,
    attack_bonus: int = 0,
    equipped: bool = True,
    proficient: bool = True,
    ability: str = "str",
    action_type: str = "mwak",
    description: str = "",
    v14: bool = True,
) -> dict[str, Any]:
    parts = damage_parts if damage_parts is not None else [["1d8 + @mod", "slashing"]]
    return make_dnd_item(
        item_id,
        name,
        "weapon",
        system_data={
            "equipped": equipped,
            "proficient": proficient,
            "ability": ability,
            "actionType": action_type,
            "attackBonus": attack_bonus,
            "damage": {"parts": parts},
            "description": {"value": description},
            "quantity": 1,
            "weight": 3,
        },
        v14=v14,
    )


def make_dnd_spell_item(
    item_id: str,
    name: str,
    *,
    level: int = 1,
    school: str = "evo",
    prepared: bool = True,
    description: str = "",
    v14: bool = True,
) -> dict[str, Any]:
    return make_dnd_item(
        item_id,
        name,
        "spell",
        system_data={
            "level": level,
            "school": school,
            "preparation": {"mode": "prepared", "prepared": prepared},
            "activation": {"type": "action", "cost": 1},
            "range": {"value": 60, "units": "ft"},
            "duration": {"value": "", "units": "inst"},
            "description": {"value": description},
        },
        v14=v14,
    )


def make_dnd_feat_item(
    item_id: str,
    name: str,
    *,
    description: str = "",
    requirements: str = "",
    activation_type: str = "",
    v14: bool = True,
) -> dict[str, Any]:
    return make_dnd_item(
        item_id,
        name,
        "feat",
        system_data={
            "description": {"value": description},
            "requirements": requirements,
            "activation": {"type": activation_type, "cost": 1 if activation_type else None},
        },
        v14=v14,
    )


def make_dnd_class_item(
    item_id: str,
    name: str,
    *,
    levels: int = 5,
    hit_dice: str = "d10",
    spellcasting_ability: str = "",
    v14: bool = True,
) -> dict[str, Any]:
    return make_dnd_item(
        item_id,
        name,
        "class",
        system_data={
            "levels": levels,
            "hitDice": hit_dice,
            "spellcasting": {"ability": spellcasting_ability, "progression": "full" if spellcasting_ability else "none"},
        },
        v14=v14,
    )


def _default_dnd_skills(proficient_skills: Mapping[str, float] | None = None) -> dict[str, Any]:
    all_keys = (
        "acr", "ani", "arc", "ath", "dec", "his", "ins", "itm", "inv",
        "med", "nat", "prc", "prf", "per", "rel", "slt", "ste", "sur",
    )
    prof_map = proficient_skills or {}
    return {k: {"value": prof_map.get(k, 0)} for k in all_keys}


def make_dnd_v14_character(
    actor_id: str,
    name: str,
    *,
    img: str = "",
    token_img: str = "",
    level: int = 5,
    hp_value: int = 44,
    hp_max: int = 44,
    hp_temp: int = 0,
    ac_flat: int = 18,
    ac_calc: str = "flat",
    abilities: dict[str, int] | None = None,
    proficient_saves: Sequence[str] = ("str", "con"),
    proficient_skills: Mapping[str, float] | None = None,
    spellcasting_ability: str = "int",
    walk_speed: int = 30,
    race: str = "Human",
    background: str = "Soldier",
    biography: str = "",
    items: list[dict[str, Any]] | None = None,
    extra_token: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ab_vals = abilities or {"str": 16, "dex": 14, "con": 14, "int": 12, "wis": 10, "cha": 10}
    ab_block = {
        k: {
            "value": v,
            "mod": (v - 10) // 2,
            "proficient": 1 if k in proficient_saves else 0,
        }
        for k, v in ab_vals.items()
    }
    proto: dict[str, Any] = {
        "name": name,
        "texture": {"src": token_img or img, "scaleX": 1.0, "scaleY": 1.0},
        "width": 1,
        "height": 1,
        "actorLink": True,
        "disposition": 1,
        "sight": {"enabled": True, "range": 60.0, "angle": 360.0},
    }
    if extra_token:
        proto.update(extra_token)

    return {
        "_id": actor_id,
        "name": name,
        "type": "character",
        "img": img,
        "system": {
            "abilities": ab_block,
            "skills": _default_dnd_skills(proficient_skills),
            "attributes": {
                "hp": {"value": hp_value, "max": hp_max, "temp": hp_temp},
                "ac": {"flat": ac_flat, "calc": ac_calc},
                "init": {"bonus": 0},
                "movement": {"walk": walk_speed, "fly": 0, "swim": 0, "climb": 0, "burrow": 0},
                "spellcasting": spellcasting_ability,
            },
            "details": {
                "level": level,
                "race": race,
                "background": background,
                "biography": {"value": biography},
            },
            "traits": {"size": "med", "languages": {"value": ["common"]}},
        },
        "prototypeToken": proto,
        "items": list(items or []),
    }


def make_dnd_v9_character(
    actor_id: str,
    name: str,
    *,
    img: str = "",
    token_img: str = "",
    level: int = 5,
    hp_value: int = 44,
    hp_max: int = 44,
    hp_temp: int = 0,
    ac_flat: int = 18,
    ac_calc: str = "flat",
    abilities: dict[str, int] | None = None,
    proficient_saves: Sequence[str] = ("dex", "int"),
    proficient_skills: Mapping[str, float] | None = None,
    spellcasting_ability: str = "int",
    walk_speed: int = 30,
    biography: str = "",
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ab_vals = abilities or {"str": 10, "dex": 16, "con": 14, "int": 16, "wis": 12, "cha": 10}
    ab_block = {
        k: {
            "value": v,
            "mod": (v - 10) // 2,
            "proficient": 1 if k in proficient_saves else 0,
        }
        for k, v in ab_vals.items()
    }
    return {
        "_id": actor_id,
        "name": name,
        "type": "character",
        "img": img,
        "data": {
            "abilities": ab_block,
            "skills": _default_dnd_skills(proficient_skills),
            "attributes": {
                "hp": {"value": hp_value, "max": hp_max, "temp": hp_temp},
                "ac": {"flat": ac_flat, "calc": ac_calc},
                "init": {"bonus": 0},
                "movement": {"walk": walk_speed},
                "spellcasting": spellcasting_ability,
            },
            "details": {
                "level": level,
                "race": "Elf",
                "background": "Sage",
                "biography": {"value": biography},
            },
            "traits": {"size": "med"},
        },
        "token": {
            "name": name,
            "img": token_img or img,
            "width": 1,
            "height": 1,
            "scale": 1.0,
            "actorLink": True,
            "disposition": 1,
        },
        "items": list(items or []),
    }


def make_dnd_v14_npc(
    actor_id: str,
    name: str,
    *,
    img: str = "",
    token_img: str = "",
    cr: float = 3.0,
    size: str = "med",
    creature_type: str = "humanoid",
    alignment: str = "lawful evil",
    ac_flat: int = 16,
    ac_calc: str = "natural",
    hp_value: int = 58,
    hp_max: int = 58,
    hp_temp: int = 0,
    hp_formula: str = "9d8 + 18",
    abilities: dict[str, int] | None = None,
    walk_speed: int = 30,
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ab_vals = abilities or {"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 11, "cha": 12}
    ab_block = {k: {"value": v, "mod": (v - 10) // 2} for k, v in ab_vals.items()}
    return {
        "_id": actor_id,
        "name": name,
        "type": "npc",
        "img": img,
        "system": {
            "abilities": ab_block,
            "attributes": {
                "hp": {"value": hp_value, "max": hp_max, "temp": hp_temp, "formula": hp_formula},
                "ac": {"flat": ac_flat, "calc": ac_calc},
                "movement": {"walk": walk_speed},
                "senses": {"darkvision": 60, "units": "ft"},
            },
            "details": {
                "cr": cr,
                "type": {"value": creature_type},
                "alignment": alignment,
                "biography": {"value": f"{name} lore"},
            },
            "traits": {
                "size": size,
                "languages": {"value": ["common"]},
            },
        },
        "prototypeToken": {
            "name": name,
            "texture": {"src": token_img or img, "scaleX": 1.0, "scaleY": 1.0},
            "width": 1,
            "height": 1,
            "actorLink": False,
            "disposition": -1,
        },
        "items": list(items or []),
    }


def make_dnd_v9_npc(
    actor_id: str,
    name: str,
    *,
    img: str = "",
    token_img: str = "",
    cr: float = 2.0,
    size: str = "med",
    ac_flat: int | None = 15,
    ac_calc: str = "natural",
    hp_value: int = 45,
    hp_max: int = 45,
    hp_temp: int = 0,
    hp_formula: str = "6d8 + 18",
    abilities: dict[str, int] | None = None,
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ab_vals = abilities or {"str": 15, "dex": 12, "con": 14, "int": 10, "wis": 11, "cha": 10}
    ab_block = {k: {"value": v, "mod": (v - 10) // 2} for k, v in ab_vals.items()}
    return {
        "_id": actor_id,
        "name": name,
        "type": "npc",
        "img": img,
        "data": {
            "abilities": ab_block,
            "attributes": {
                "hp": {"value": hp_value, "max": hp_max, "temp": hp_temp, "formula": hp_formula},
                "ac": {"flat": ac_flat, "calc": ac_calc},
                "movement": {"walk": 30},
            },
            "details": {"cr": cr, "alignment": "neutral", "type": {"value": "monstrosity"}},
            "traits": {"size": size},
        },
        "token": {
            "name": name,
            "img": token_img or img,
            "width": 1,
            "height": 1,
            "scale": 1.0,
            "actorLink": False,
            "disposition": -1,
        },
        "items": list(items or []),
    }


def make_v9_token_override(
    token_id: str,
    name: str,
    *,
    actor_id: str | None,
    img: str = "",
    x: int = 300,
    y: int = 300,
    hp_override: dict[str, Any] | None = None,
    ac_override: dict[str, Any] | None = None,
    actor_link: bool = False,
    disposition: int = -1,
    hidden: bool = False,
) -> dict[str, Any]:
    tok = make_v9_token(
        token_id,
        name,
        actor_id=actor_id,  # type: ignore[arg-type]
        img=img,
        x=x,
        y=y,
        disposition=disposition,
        hidden=hidden,
    )
    tok["actorLink"] = actor_link
    attrs: dict[str, Any] = {}
    if hp_override is not None:
        attrs["hp"] = hp_override
    if ac_override is not None:
        attrs["ac"] = ac_override
    if attrs:
        tok["actorData"] = {"data": {"attributes": attrs}}
    return tok


def make_v13_token_override(
    token_id: str,
    name: str,
    *,
    actor_id: str | None,
    img: str = "",
    x: int = 300,
    y: int = 300,
    width: float = 1,
    height: float = 1,
    hp_override: dict[str, Any] | None = None,
    ac_override: dict[str, Any] | None = None,
    actor_link: bool = False,
    disposition: int = -1,
    hidden: bool = False,
    sight_enabled: bool = False,
    sight_range: float = 0.0,
) -> dict[str, Any]:
    delta_attrs: dict[str, Any] = {}
    if hp_override is not None:
        delta_attrs["hp"] = hp_override
    if ac_override is not None:
        delta_attrs["ac"] = ac_override
    delta: dict[str, Any] = {}
    if delta_attrs:
        delta["system"] = {"attributes": delta_attrs}
    return {
        "_id": token_id,
        "name": name,
        "actorId": actor_id,
        "actorLink": actor_link,
        "texture": {"src": img, "scaleX": 1.0, "scaleY": 1.0},
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "rotation": 0.0,
        "hidden": hidden,
        "disposition": disposition,
        "sight": {"enabled": sight_enabled, "range": sight_range, "angle": 360.0},
        "delta": delta,
    }


# ---------------------------------------------------------------------------
# PF2e & FVTT `module.json` Adventure Fixture Builders
# ---------------------------------------------------------------------------

def make_pf2e_actor(
    actor_id: str,
    name: str,
    *,
    actor_type: str = "npc",
    hp_value: int | None = 30,
    hp_max: int | None = 30,
    hp_temp: int | None = 0,
    ac_value: int | None = 18,
    level: int = 3,
    size: str = "med",
    speed: int | None = 25,
    perception: int = 8,
    abilities: dict[str, int] | None = None,
    img: str = "",
    token_img: str = "",
    actor_link: bool | None = None,
    has_hp_block: bool = True,
    items: list[dict[str, Any]] | None = None,
    extra_token: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ab_mods = abilities or {"str": 3, "dex": 2, "con": 2, "int": 0, "wis": 1, "cha": 1}
    ab_block = {k: {"mod": v} for k, v in ab_mods.items()}

    attributes: dict[str, Any] = {}
    if has_hp_block and actor_type != "loot":
        attributes["hp"] = {"value": hp_value, "max": hp_max, "temp": hp_temp if hp_temp is not None else 0}
    else:
        attributes["hp"] = None
    if ac_value is not None and actor_type != "loot":
        attributes["ac"] = {"value": ac_value}
    else:
        attributes["ac"] = None
    if speed is not None:
        attributes["speed"] = {"value": speed}

    linked = (actor_type == "character") if actor_link is None else actor_link
    disposition = 1 if actor_type == "character" else (0 if actor_type in ("loot", "hazard") else -1)
    proto: dict[str, Any] = {
        "name": name,
        "texture": {"src": token_img or img, "scaleX": 1.0, "scaleY": 1.0},
        "width": 1,
        "height": 1,
        "actorLink": linked,
        "disposition": disposition,
    }
    if extra_token:
        proto.update(extra_token)

    return {
        "_id": actor_id,
        "name": name,
        "type": actor_type,
        "img": img,
        "system": {
            "abilities": ab_block,
            "attributes": attributes,
            "details": {
                "level": {"value": level},
                "publicNotes": f"<p>{name} notes</p>",
            },
            "perception": {"mod": perception},
            "traits": {"size": {"value": size}, "value": []},
        },
        "prototypeToken": proto,
        "items": list(items or []),
    }


def make_pf2e_scene(
    scene_id: str,
    name: str,
    *,
    active: bool = True,
    width: int = 2400,
    height: int = 1800,
    grid_size: int = 100,
    background_src: str | None = None,
    foreground_src: str | None = None,
    folder: str | None = None,
    tokens: list[dict[str, Any]] | None = None,
    walls: list[dict[str, Any]] | None = None,
    lights: list[dict[str, Any]] | None = None,
    tiles: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "_id": scene_id,
        "name": name,
        "active": active,
        "navigation": True,
        "width": width,
        "height": height,
        "padding": 0.0,
        "shiftX": 0,
        "shiftY": 0,
        "background": {"src": background_src},
        "foreground": foreground_src,
        "grid": {
            "size": grid_size,
            "type": 1,
            "distance": 5,
            "units": "ft",
            "color": "#000000",
            "alpha": 0.2,
        },
        "folder": folder,
        "tokenVision": True,
        "globalLight": False,
        "tokens": list(tokens or []),
        "walls": list(walls or []),
        "lights": list(lights or []),
        "tiles": list(tiles or []),
        "notes": [],
        "sounds": [],
        "drawings": [],
        "templates": [],
    }


def make_module_json(
    *,
    module_id: str = "test-pf2e-mod",
    title: str = "Test PF2e Adventure Module",
    version: str = "13.0.0",
    system: str = "pf2e",
    packs: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    pack_list = (
        list(packs)
        if packs is not None
        else [{"name": "adventures", "label": "Adventures", "path": "packs/adventures", "type": "Adventure", "system": system}]
    )
    doc: dict[str, Any] = {
        "id": module_id,
        "title": title,
        "version": version,
        "compatibility": {"minimum": "13", "verified": "13"},
        "relationships": {"systems": [{"id": system, "type": "system"}]},
        "packs": pack_list,
    }
    if extra:
        doc.update(extra)
    return doc


def write_adventure_module(
    target_dir: Path,
    *,
    module_json: dict[str, Any] | None = None,
    adventure_id: str = "adv00001",
    adventure_name: str = "Test Adventure",
    scenes: Sequence[dict[str, Any]] = (),
    actors: Sequence[dict[str, Any]] = (),
    folders: Sequence[dict[str, Any]] = (),
    items: Sequence[dict[str, Any]] = (),
    journal: Sequence[dict[str, Any]] = (),
    macros: Sequence[dict[str, Any]] = (),
    pack_name: str = "adventures",
    extra_packs: dict[str, Sequence[tuple[bytes, int, int, bytes]]] | None = None,
    wal_ops: Sequence[tuple[int, Sequence[tuple[str, bytes, bytes]]]] = (),
    assets: dict[str, bytes] | None = None,
    nedb_pack: bool = False,
) -> Path:
    """Create an unpacked FVTT v13 `module.json` + `packs/<pack_name>/` Adventure module."""
    target_dir.mkdir(parents=True, exist_ok=True)
    mjson = module_json if module_json is not None else make_module_json()
    mj_path = write_json_file(target_dir / "module.json", mjson)

    adv_doc = {
        "_id": adventure_id,
        "name": adventure_name,
        "scenes": list(scenes),
        "actors": list(actors),
        "folders": list(folders),
        "items": list(items),
        "journal": list(journal),
        "macros": list(macros),
    }

    packs_dir = target_dir / "packs"
    packs_dir.mkdir(parents=True, exist_ok=True)
    if nedb_pack:
        write_nedb_file(packs_dir / f"{pack_name}.db", [adv_doc])
    else:
        records = [
            (
                f"!adventures!{adventure_id}".encode("utf-8"),
                1,
                1,
                json.dumps(adv_doc, ensure_ascii=False).encode("utf-8"),
            )
        ]
        write_leveldb_collection(packs_dir / pack_name, ldb_records=records, wal_batches=wal_ops)

    if extra_packs:
        for p_name, recs in extra_packs.items():
            write_leveldb_collection(packs_dir / p_name, ldb_records=recs)

    if assets:
        for rel, payload in assets.items():
            ap = target_dir / rel
            ap.parent.mkdir(parents=True, exist_ok=True)
            ap.write_bytes(payload)

    return mj_path
