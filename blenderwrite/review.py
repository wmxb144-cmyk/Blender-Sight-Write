# SPDX-License-Identifier: GPL-3.0-or-later
import bpy,runpy,os,time
from pathlib import Path
work=Path(os.environ["BW_REVIEW"])
runtime=runpy.run_path(str(Path(__file__).parent/"runtime.py"))
last=time.monotonic()
count=0
def finish():
    global last,count
    total=runtime["stats"]["ok"]+runtime["stats"]["failed"]
    if total!=count:
        last,count=time.monotonic(),total
    if (work/"finish").exists() or time.monotonic()-last>100:
        bpy.ops.wm.quit_blender()
        return None
    return .2
bpy.app.timers.register(finish)
