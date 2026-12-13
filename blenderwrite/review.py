# SPDX-License-Identifier: GPL-3.0-or-later
import bpy,runpy,os
from pathlib import Path
work=Path(os.environ["BW_REVIEW"])
runpy.run_path(str(Path(__file__).parent/"runtime.py"))
def finish():
    if (work/"finish").exists():
        bpy.ops.wm.quit_blender()
        return None
    return .2
bpy.app.timers.register(finish)
