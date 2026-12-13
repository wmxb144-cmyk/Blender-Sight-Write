# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import runpy
import traceback
import uuid
from pathlib import Path

import bpy


space = bpy.context.space_data
text_path = space.text.filepath if space and space.type == "TEXT_EDITOR" and space.text else ""
SCRIPT_DIR = Path(bpy.path.abspath(text_path) if text_path else __file__).resolve().parent
PACKAGE_DIR = SCRIPT_DIR if (SCRIPT_DIR / "capture_runtime.py").is_file() else SCRIPT_DIR.parent
runtime = runpy.run_path(str(PACKAGE_DIR / "capture_runtime.py"))
ROOT = runtime["ROOT"]
OUTPUT = ROOT / "renders" / "codex-visual"
BRIDGE_KEY = "_codex_blender_inspect_share"
PROTOCOL = "codex-inspect-v2.1"


def write_json(path, value):
    pending = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        pending.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def integer(value, lower, upper):
    return type(value) is int and lower <= value <= upper


def validated_capture(settings):
    if not isinstance(settings, dict):
        raise ValueError("Missing capture settings.")
    mode = settings.get("view")
    if mode == "visibility":
        if set(settings)!={"view","target","group","auto_group","camera","frame","size","paths"}:
            raise ValueError("Unexpected visibility parameters")
        paths=settings["paths"]
        if not isinstance(paths,list) or len(paths)!=3 or not integer(settings["size"],256,2048):
            raise ValueError("Expected three visibility images")
        if settings["frame"] is not None and not integer(settings["frame"],-1048574,1048574):
            raise ValueError("Invalid frame")
    elif mode == "passes":
        if set(settings) != {"view","channels","size","camera","object_name","box","paths"}:
            raise ValueError("Unexpected pass settings")
        channels=settings["channels"]
        paths=settings["paths"]
        if (not isinstance(paths,list) or not isinstance(channels,list) or
            not 1<=len(paths)==len(channels)==len(set(channels))<=8 or
            set(channels)-{"solid","wire","depth","normal","id","ao","render","material","context"} or
            not integer(settings["size"],256,2048)):
            raise ValueError("Invalid passes")
        if set(channels)&{"render","material"} and (settings["size"]>960 or settings["box"] or settings["object_name"]):
            raise ValueError("Cycles previews require a full frame at up to 960 px")
        if "ao" in channels and settings["size"]>1280:
            raise ValueError("AO supports up to 1280 px")
        if settings["box"] is not None:
            x,y,r,b=settings["box"]
            if not (0<=x<r<=1 and 0<=y<b<=1 and min(r-x,b-y)>=.0001):
                raise ValueError("Invalid crop")
    elif mode == "custom":
        if set(settings) != {"view","max_size","path","eye","target","lens"} or not integer(settings["max_size"],256,1600):
            raise ValueError("Invalid custom view")
        paths = [settings["path"]]
    elif mode in ("viewport", "camera"):
        if set(settings) != {"view", "max_size", "path"} or not integer(settings["max_size"], 256, 1600):
            raise ValueError("Invalid single-view settings.")
        paths = [settings["path"]]
    elif mode in ("camera_frames", "object"):
        common = {"view", "tile_size", "paths"}
        fields = {"frames"} if mode == "camera_frames" else {"object_name", "include_children", "wireframe"}
        if set(settings) != common | fields or not integer(settings["tile_size"], 256, 640):
            raise ValueError("Invalid contact-sheet settings.")
        paths = settings["paths"]
        if not isinstance(paths, list):
            raise ValueError("Expected a list of PNG paths.")
        if mode == "camera_frames":
            frames = settings["frames"]
            valid = (frames is None and len(paths) == 4) or (
                isinstance(frames, list) and 1 <= len(frames) == len(paths) <= 12
                and all(integer(frame, -1048574, 1048574) for frame in frames)
            )
        else:
            name = settings["object_name"]
            valid = (isinstance(name, str) and 1 <= len(name) <= 256 and len(paths) == 3
                     and all(type(settings[key]) is bool for key in ("include_children", "wireframe")))
        if not valid:
            raise ValueError("Invalid frame list or object options.")
    else:
        raise ValueError("Unsupported capture mode.")

    output_dir = OUTPUT.resolve()
    normalized_paths = []
    for name in paths:
        path = Path(name).resolve()
        if not path.is_relative_to(output_dir) or path.suffix.lower() != ".png" or path.exists():
            raise ValueError("Captures must use new PNG files in the package output directory.")
        normalized_paths.append(str(path))
    if len(set(normalized_paths)) != len(normalized_paths):
        raise ValueError("Duplicate PNG paths.")
    key = "path" if mode in ("viewport", "camera", "custom") else "paths"
    return {**settings, key: normalized_paths[0] if key == "path" else normalized_paths}


def connect():
    bridge = ROOT / f"blender_connection_{uuid.uuid4().hex[:12]}"
    bridge.mkdir()
    inbox = bridge / "request.json"
    response = bridge / "response.json"
    locator = ROOT / "blender_active_connection.json"

    def poll():
        if not inbox.exists():
            return 0.2
        request_id = None
        try:
            raw = inbox.read_bytes()
            inbox.unlink()
            if len(raw) > 32768:
                raise ValueError("Inspection request exceeds 32 KiB.")
            request = json.loads(raw)
            request_id = request["id"]
            operation = request["operation"]
            if operation == "status":
                code = runtime["STATUS_CODE"]
            elif operation in ("check", "fingerprint", "audit"):
                code = runtime["analysis_code"](operation, request["settings"])
            elif operation == "capture":
                code = runtime["capture_code"](validated_capture(request["settings"]))
            else:
                raise ValueError("Unsupported inspection operation.")
            scope = {"bpy": bpy}
            exec(compile(code, "<codex-blender-inspect>", "exec"), scope)
            payload = {"id": request_id, "ok": True, "result": scope["result"]}
        except Exception:
            payload = {"id": request_id, "ok": False, "error": traceback.format_exc()}
        write_json(response, payload)
        return 0.2

    old = bpy.app.driver_namespace.get(BRIDGE_KEY)
    if old and bpy.app.timers.is_registered(old):
        bpy.app.timers.unregister(old)
    bpy.app.timers.register(poll, first_interval=0.1)
    bpy.app.driver_namespace[BRIDGE_KEY] = poll
    write_json(bridge / "connected.json", {"pid": os.getpid(), "protocol": PROTOCOL})
    write_json(locator, {"bridge_dir": str(bridge), "pid": os.getpid()})
    print(f"Codex Blender Inspector connected: {bpy.data.filepath or '(unsaved scene)'}")


if __name__ == "__main__":
    connect()
