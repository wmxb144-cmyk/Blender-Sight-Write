# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATUS_CODE = '''
import os
scene = bpy.context.scene
result = {
    "pid": os.getpid(), "version": bpy.app.version_string, "file": bpy.data.filepath,
    "scene": scene.name, "frame": scene.frame_current,
    "frame_range": [scene.frame_start, scene.frame_end],
    "camera": scene.camera.name if scene.camera else None,
}
'''


def analysis_code(operation, params):
    script = {"check": "check.py", "fingerprint": "fingerprint.py", "audit": "audit.py"}[operation]
    support = (HERE/"scope.py").read_text(encoding="utf8") if operation in {"check","audit"} else ""
    return f"_BS_P = {params!r}\n" + support + "\n" + (HERE / script).read_text(encoding="utf8")


def capture_code(settings):
    source = (HERE / "capture.py").read_text(encoding="utf-8")
    if settings["view"] in ("passes","visibility"):
        source = (HERE/"scope.py").read_text(encoding="utf8") + "\n" + (HERE / "passes.py").read_text(encoding="utf8") + "\n\n" + source
    elif settings["view"] == "object":
        source = (HERE / "object_preview.py").read_text(encoding="utf-8") + "\n\n" + source
    return f"settings = {settings!r}\n{source}"
