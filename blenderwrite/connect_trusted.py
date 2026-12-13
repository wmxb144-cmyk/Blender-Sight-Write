# SPDX-License-Identifier: GPL-3.0-or-later
"""Run this file in Blender Scripting once per Blender process."""
import bpy, runpy
from pathlib import Path

space = bpy.context.space_data
text = space.text if space and space.type == "TEXT_EDITOR" else None
base = Path(bpy.path.abspath(text.filepath) if text and text.filepath else __file__).resolve().parent
runpy.run_path(str(base/"runtime.py"),init_globals={"TRUSTED":True})
