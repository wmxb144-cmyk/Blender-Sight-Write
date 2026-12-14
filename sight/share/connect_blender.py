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


validated_capture = runpy.run_path(str(PACKAGE_DIR / "validators.py"))["validated_capture"]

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
