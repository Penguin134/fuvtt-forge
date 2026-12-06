"""Render a standalone Control from a disposable build project without a visible window."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import struct
import subprocess
import sys
import uuid


PROBE_GD = '''extends SceneTree

func _initialize() -> void:
	call_deferred(&"_capture")

func _capture() -> void:
	var scene_path: String = ""
	var screenshot_path: String = ""
	for argument: String in OS.get_cmdline_user_args():
		if argument.begins_with("--scene="):
			scene_path = argument.trim_prefix("--scene=")
		elif argument.begins_with("--screenshot="):
			screenshot_path = argument.trim_prefix("--screenshot=")
	var scene := load(scene_path) as PackedScene
	if scene == null:
		printerr("PANEL_RENDER_FAIL: scene could not be loaded")
		quit(1)
		return
	var instance: Node = scene.instantiate()
	if not (instance is Control):
		instance.free()
		printerr("PANEL_RENDER_FAIL: root must be Control")
		quit(1)
		return
	var layout := Control.new()
	get_root().add_child(layout)
	layout.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var panel := instance as Control
	layout.add_child(panel)
	panel.position = Vector2(24, 24)
	var available: Vector2 = get_root().get_visible_rect().size - Vector2(48, 48)
	panel.size = available
	if panel.has_method(&"activate"):
		panel.call(&"activate")
	for frame: int in range(8):
		await process_frame
	# 初始换行和主题可能临时抬高最小尺寸，待布局稳定后再次约束。
	panel.size = available
	for frame: int in range(4):
		await process_frame
	if not get_root().get_visible_rect().encloses(panel.get_global_rect()):
		printerr("PANEL_RENDER_FAIL: panel exceeds capture bounds; increase width/height")
		layout.free()
		quit(1)
		return
	await RenderingServer.frame_post_draw
	var image: Image = get_root().get_texture().get_image()
	var saved: bool = image != null and not image.is_empty() and image.save_png(screenshot_path) == OK
	layout.free()
	scene = null
	print("PANEL_RENDER_OK" if saved else "PANEL_RENDER_FAIL: screenshot not saved")
	quit(0 if saved else 1)
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mod", help="Plugin directory name under mods/")
    parser.add_argument("--project", required=True, type=Path, help="Existing preview project under build/")
    parser.add_argument("--scene", required=True, help="Standalone res:// Control scene in the preview project")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=640)
    args = parser.parse_args()
    workspace = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(workspace / "shared" / "tools"))
    from fuvtt_devtools.env_config import load_config
    from fuvtt_devtools.host_verifier import analyze_godot_logs
    from fuvtt_devtools.win32_wid_host import HiddenWin32WindowHost

    config = load_config(workspace)
    if args.mod in (".", "..") or "/" in args.mod or "\\" in args.mod or not args.mod:
        parser.error("mod must be a single directory name")
    if not (config.mods_dir / args.mod / "plugin.json").is_file():
        parser.error("mod/plugin.json does not exist")
    project = (workspace / args.project).resolve()
    if not project.is_relative_to(config.build_dir.resolve()) or not (project / "project.godot").is_file():
        parser.error("project must be an existing disposable Godot project inside BUILD_DIR")
    relative_scene = args.scene.removeprefix("res://")
    if not args.scene.startswith("res://") or ".." in PurePosixPath(relative_scene).parts or "\\" in relative_scene:
        parser.error("scene must be a res:// path without traversal")
    scene_file = (project / relative_scene).resolve()
    if not scene_file.is_relative_to(project) or not scene_file.is_file():
        parser.error("scene must exist inside the preview project")
    if not 320 <= args.width <= 2560 or not 240 <= args.height <= 2560:
        parser.error("width must be 320..2560 and height 240..2560")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    evidence = config.build_dir / args.mod / "panel_render" / run_id
    evidence.mkdir(parents=True, exist_ok=True)
    isolation = evidence / "godot-home"
    isolation.mkdir()
    environment = os.environ.copy()
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        environment[key] = str(isolation)
    environment["GODOT_SILENCE_ROOT_WARNING"] = "1"
    probe_file = project / ".fuvtt_panel_probe.gd"
    probe_file.write_text(PROBE_GD, encoding="utf-8", newline="\n")
    screenshot = evidence / "panel.png"
    log_file = evidence / "godot.log"
    result = {"ok": False, "scope": "standalone_panel", "scene": args.scene}
    try:
        with HiddenWin32WindowHost(width=args.width, height=args.height) as window:
            process = subprocess.run(
                [str(config.resolve_godot_bin()), *window.build_godot_args(quit_after=240),
                 "--path", str(project), "--script", "res://" + probe_file.name,
                 "--log-file", str(log_file), "--", "--scene=" + args.scene,
                 "--screenshot=" + screenshot.as_posix()],
                cwd=project, env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=45, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            telemetry = window.snapshot_telemetry()
        stdout = config.redact_path(process.stdout)
        stderr = config.redact_path(process.stderr)
        (evidence / "stdout.log").write_text(stdout, encoding="utf-8")
        (evidence / "stderr.log").write_text(stderr, encoding="utf-8")
        logs = log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""
        findings = analyze_godot_logs(logs, process.stdout, process.stderr)
        result.update(exit_code=process.returncode, findings=[config.redact_path(str(item)) for item in findings],
                      focus_unchanged=telemetry.focus_unchanged, parent_visible=telemetry.parent_visible)
        if screenshot.is_file():
            with screenshot.open("rb") as handle:
                header = handle.read(24)
            width, height = struct.unpack(">II", header[16:24])
            result.update(screenshot=screenshot.relative_to(workspace).as_posix(), width=width, height=height,
                          image_within_limits=screenshot.stat().st_size <= 2 * 1024 * 1024 and max(width, height) <= 2560)
        result["ok"] = (process.returncode == 0 and "PANEL_RENDER_OK" in stdout and not findings
                        and screenshot.is_file() and telemetry.focus_unchanged and not telemetry.parent_visible)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, struct.error) as error:
        result["error"] = config.redact_path(str(error))
    (evidence / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True, indent=2))
    print("Evidence: " + evidence.relative_to(workspace).as_posix())
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
