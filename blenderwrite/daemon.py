# SPDX-License-Identifier: GPL-3.0-or-later
import bpy,sys,time,runpy,traceback,json,os
from pathlib import Path
home=Path(sys.argv[-1])
base=Path(__file__).parent
job=home/"job"
idle=time.monotonic()
while not (home/"stop").exists():
    if not job.exists():
        if time.monotonic()-idle>90:
            (home/"closing").touch()
            if not job.exists():break
        time.sleep(.04)
        continue
    try:
        folder=Path(job.read_text("utf8"))
        job.unlink()
    except (PermissionError,FileNotFoundError):
        time.sleep(.05)
        continue
    try:
        req=json.loads((folder/"request.json").read_bytes())
        path=req["expected_source"]
        if path:
            if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=path,load_ui=False,use_scripts=False):
                raise ValueError("Open failed")
        else:bpy.ops.wm.read_factory_settings(use_empty=True)
        sys.argv[-1]=str(folder)
        runpy.run_path(str(base/"worker.py"))
    except BaseException:
        (folder/'answer.tmp').write_text(json.dumps(dict(ok=False,error=traceback.format_exc())))
    for attempt in range(30):
        try:
            (folder/'answer.tmp').replace(folder/'answer.json')
            break
        except PermissionError:time.sleep(.04)
    else:raise RuntimeError("Result remained locked")
    idle=time.monotonic()
