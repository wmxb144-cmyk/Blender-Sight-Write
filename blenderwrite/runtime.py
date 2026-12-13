# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in Blender Scripting. All bpy access stays on Blender's main thread."""
import ast, bpy, msvcrt, os, runpy, time, traceback, uuid
from pathlib import Path

base = Path(__file__).resolve().parent
io = runpy.run_path(str(base/"transport.py"))
home, active, sight, write, store = (io[k] for k in ("HOME","ACTIVE","SIGHT","WRITE","STORE"))
put, read = io["put"], io["read"]
runtime = None
if (sight/"capture_runtime.py").is_file():
    runtime = runpy.run_path(str(sight/"capture_runtime.py"))
    # Reuse the installed validators without activating Sight's second polling loop.
    src = sight/"share/connect_blender.py"
    tree = ast.parse(src.read_text("utf-8-sig"))
    tree.body = [n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ("integer","validated_capture")]
    validators = dict(Path=Path, OUTPUT=runtime["ROOT"]/"renders/codex-visual")
    exec(compile(tree,str(src),"exec"), validators)
    validate = validators["validated_capture"]
live = compile((write/"live.py").read_text("utf-8-sig"),"<BlenderWrite>","exec")
ops=runpy.run_path(str(base/"operations.py"))
trusted=globals().get("TRUSTED",False)
slot = "_blenderwrite_v20"


def dispatch(q):
    channel, op, p = q["channel"], q["op"], q["params"]
    scope = dict(bpy=bpy)
    if channel == "bridge" and op == "status":
        return dict(version="2.0.0",pid=os.getpid(),session=sid,blender=bpy.app.version_string,
                    file=bpy.data.filepath,scene=bpy.context.scene.name,frame=bpy.context.scene.frame_current,
                    trusted_live_exec=trusted,queued=sum(1 for _ in folder.glob("*.job")),completed=stats["ok"],failed=stats["failed"])
    if channel=="write" and op in ("sync","unsync","execute"):
        if bpy.context.mode!="OBJECT" or bpy.context.screen.is_animation_playing:raise ValueError("Pause and enter Object mode")
        if op=="unsync":
            if p["connection"]!=sid:raise ValueError("Different connection")
            return ops["revert"](p)
        if dispatch(dict(channel="write",op="status",params=dict(names=[])))["token"]!=p["token"]:
            raise ValueError("Stale live token")
        if op=="sync":return dict(ops["sync"](p,store),connection=sid)
        if not trusted:raise ValueError("Live execution disabled")
        return ops["execute"](p)
    if channel == "sight" and runtime:
        if op == "status":
            code = runtime["STATUS_CODE"]
        elif op == "capture":
            code = runtime["capture_code"](validate(p))
        elif op in ("audit","check","fingerprint"):
            code = runtime["analysis_code"](op,p)
        else:
            raise ValueError("Unknown inspection")
    elif channel == "write" and op in ("patch","status","snapshot"):
        if op == "snapshot":
            dest = Path(p["path"]).resolve()
            if not dest.is_relative_to(store.resolve()) or dest.name != "scene.blend":
                raise ValueError("Invalid snapshot destination")
        scope["_bw_request"] = {**p,"op":op}
        code = live
    else:
        raise ValueError("Unsupported command")
    exec(code,scope)
    return scope["result"]


def stop():
    try:
        if active.exists() and read(active)["session"] == sid:
            active.unlink()
    finally:
        lock.close()
        if getattr(bpy,slot,None) is stop:
            delattr(bpy,slot)


def consume(task):
    claimed = task.with_suffix(".running")
    try:
        task.rename(claimed)
    except FileNotFoundError:
        return
    reply = task.with_suffix(".reply")
    answer = dict(id=task.stem,session=sid)
    try:
        if claimed.stat().st_size > 524288:
            raise ValueError("Request exceeds 512 KiB")
        q = read(claimed)
        if q["session"]!=sid or q["id"]!=task.stem or time.time()>=q["expires"]:
            raise ValueError("Stale request")
        answer["result"] = dispatch(q)
        put(reply,answer)
        stats["ok"] += 1
    except Exception:
        stats["failed"] += 1
        answer.pop("result",None)
        put(reply,dict(answer,error=traceback.format_exc()[-3000:]))
    finally:
        claimed.unlink(missing_ok=True)


def poll():
    if getattr(bpy,slot,None) is not stop:
        return None
    try:
        if (folder/"disconnect").exists():
            stop()
            return None
        if time.monotonic()-stats["last"]>1:
            (folder/"heartbeat").touch()
            stats["last"]=time.monotonic()
        job = min(folder.glob("*.job"),default=None)
        if job:
            consume(job)
            return .01
    except Exception:
        traceback.print_exc()
        return .5
    return .06


def start():
    global lock, folder, sid, stats
    if getattr(bpy,slot,None):
        print("BlenderWrite already running")
        return
    home.mkdir(parents=True,exist_ok=True)
    lock = (home/"owner.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        lock.close()
        raise RuntimeError("Another Blender owns this project. Disconnect it first.")
    sid = uuid.uuid4().hex
    folder = home/sid
    stats = dict(last=0,ok=0,failed=0)
    try:
        folder.mkdir()
        (folder/"heartbeat").touch()
        setattr(bpy,slot,stop)
        bpy.app.timers.register(poll,first_interval=.05,persistent=True)
        put(active,dict(session=sid,pid=os.getpid()))
    except Exception:
        stop()
        raise
    print("BlenderWrite 2.0.0 ready",os.getpid())


start()
