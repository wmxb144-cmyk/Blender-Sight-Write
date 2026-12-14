# SPDX-License-Identifier: GPL-3.0-or-later
"""BlenderWrite 2.1: optimistic live patches and immutable Blender file revisions."""
from pathlib import Path
import contextlib, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, uuid
from mcp.server.fastmcp import FastMCP, Image
from mcp.types import ToolAnnotations

BASE=Path(__file__).resolve().parent
from transport import STORE
from paths import blender_binary
BLENDER=blender_binary()
from transport import call
import pool
mcp=FastMCP("BlenderWrite",instructions="Use live_status then live_patch for guarded small edits. For trusted bpy code use begin/apply/preview/export. Branch edits do not update the live file. Do not edit internal scene.blend files. Re-read status on conflicts. Never run untrusted scripts.")
RO=ToolAnnotations(readOnlyHint=True,openWorldHint=False)


def uid():
    return uuid.uuid4().hex[:16]


def valid(key):
    if not re.fullmatch("[0-9a-f]{16}",key):
        raise ValueError("Invalid ID")
    return key


def dump(path,value):
    data=json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)
    temp=path.with_name(path.name+'.'+uid()+'.tmp')
    with temp.open("x",encoding="utf8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)


def read(path):
    return json.loads(path.read_text("utf8"))


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file,"sha256").hexdigest()


@contextlib.contextmanager
def lock(directory):
    # OS releases this lock even if the MCP host terminates.
    with (directory/"write.lock").open("a+b") as file:
        file.seek(0)
        if os.name=="nt":
            import msvcrt
            msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def live_call(op,**kwargs):
    return call("write",op,kwargs,timeout=90)


@mcp.tool(annotations=RO)
def bw_connection()->dict:
    """Check active Blender PID, session, file and queue counters."""
    return call("bridge","status",timeout=5)


@mcp.tool(annotations=RO)
def bw_live_status(names:list[str]|None=None)->dict:
    """Read PID/file/scene/frame and specified objects. Pass exactly the edit target names to get a token.
    Omit names for a snapshot identity token. Values are local Blender units and radians.
    """
    if len(names or [])>64:
        raise ValueError("At most 64 objects per live patch")
    return live_call("status",names=names or [])


@mcp.tool()
def bw_live_patch(token:str,changes:dict[str,dict])->dict:
    """Atomically validate then apply supported properties without saving the live file.
    Example changes={"Cube":{"location":[1,2,3],"scale":[1,1,1]}}.
    Also rotation_euler, color RGBA, hide_render, hide_viewport, lens, shift_x/y, clip_start/end,
    dof.focus_distance, energy, light_color, shadow_soft_size, angle, base_color, roughness, metallic.
    """
    if not 1<=len(changes)<=64:
        raise ValueError("Expected 1 to 64 object edits")
    json.dumps(changes,allow_nan=False)
    journal=STORE/"live"
    journal.mkdir(parents=True,exist_ok=True)
    with lock(journal):
        names=list(changes)
        old=bw_live_status(names)
        if old["token"]!=token:
            raise ValueError("Conflict: read a fresh token for these exact targets")
        reverse = {}
        for name, patch in changes.items():
            values = old["objects"][name]["values"]
            if not patch:
                raise ValueError(f"Empty patch for {name}")
            unknown = sorted(patch.keys() - values.keys())
            if unknown:
                raise ValueError(f"Unsupported property for {name}: {', '.join(unknown)}. Available: {', '.join(sorted(values))}")
            reverse[name] = {field: values[field] for field in patch}
        patch_id=uid()
        path=journal/(patch_id+".json")
        entry=dict(before=old,undo=reverse,changes=changes,phase="pending")
        dump(path,entry)
        try:
            after=live_call("patch",names=names,changes=changes,token=token)
        except Exception as exc:
            raise RuntimeError(f"Patch {patch_id} not confirmed. Recheck live values. {exc}") from exc
        entry.update(phase="done",after=after)
        dump(path,entry)
        return dict(patch_id=patch_id,after=after,saved=False)


@mcp.tool()
def bw_live_revert(patch_id:str)->dict:
    """Reverse a confirmed live patch if the guarded state still matches, without saving."""
    folder=STORE/"live"
    path=folder/(valid(patch_id)+".json")
    with lock(folder):
        entry=read(path)
        if entry["phase"]!="done":
            raise ValueError("Not a confirmed, unreverted patch")
        if entry.get("kind")=="sync":
            after=live_call("unsync",**entry["undo"])
            entry["phase"]="reverted"
            dump(path,entry)
            return after
        after=live_call("patch",names=list(entry["undo"]),changes=entry["undo"],token=entry["after"]["token"])
        entry.update(phase="reverted")
        dump(path,entry)
        return after


def run(folder,mode,source=None,timeout=120,*,isolate=False,**args):
    if not 1<=timeout<=300:
        raise ValueError("timeout must be 1–300 seconds")
    dump(folder/"request.json",dict(mode=mode,expected_source=str(source) if source else None,**args))
    return pool.submit(BLENDER,folder,timeout,isolate=isolate)
def session_root(session):
    return STORE/"sessions"/valid(session)


def file_at(root,record):
    path=root/valid(record["id"])/"scene.blend"
    if not path.is_file() or sha(path)!=record["sha256"]:
        raise ValueError("Checkpoint modified or missing. External edits will not be overwritten.")
    return path


def summary(meta):
    return dict(session=meta["session"],revision=meta["revision"],head=meta["head"],
                source=meta["source"],versions=len(meta["versions"]))


def publish(root,meta,folder,label,state,info):
    file=folder/"scene.blend"
    if not file.is_file() or file.stat().st_size<32:
        raise RuntimeError("Missing Blender checkpoint")
    record=dict(id=folder.name,parent=meta.get("head"),label=label,time=int(time.time()),
                sha256=sha(file),bytes=file.stat().st_size,scene=info)
    dump(folder/"state.json",state)
    record['state_sha256']=sha(folder/"state.json")
    meta["versions"].append(record)
    meta.update(head=record["id"],revision=uid())
    dump(root/"history.json",meta)
    return dict(**summary(meta),checkpoint=record)


@mcp.tool()
def bw_begin(source:str|None=None, live_token:str|None=None,temporary_days:int|None=None)->dict:
    """Branch from an absolute .blend, or snapshot unsaved live state using a no-names token.
    Optional temporary_days (1..365) prunes intermediate versions after inactivity; leave unset for permanent history.
    Omit both to start empty. Never saves over the source or switches the live file.
    """
    if source is not None and live_token is not None:
        raise ValueError("Choose one source")
    if temporary_days is not None and not 1<=temporary_days<=365:
        raise ValueError("temporary_days must be 1..365")
    sid=uid()
    root=session_root(sid)
    folder=root/uid()
    folder.mkdir(parents=True)
    meta=dict(session=sid,versions=[],source=None,temporary_days=temporary_days)
    if live_token is not None:
        info=live_call("snapshot",names=[],token=live_token,path=str(folder/"scene.blend"))
        meta["source"]=dict(live_pid=info["pid"],file=info["file"])
    elif source is not None:
        src=Path(source).expanduser()
        if not src.is_absolute() or not src.is_file() or src.suffix.lower()!=".blend":
            raise ValueError("Expected an absolute path to an existing .blend file")
        checksum=sha(src)
        info=run(folder,"open",src)
        if checksum!=sha(src):
            raise ValueError("Source changed while copying. Start a new branch")
        meta["source"]=dict(file=str(src),sha256=checksum)
    else:
        info=run(folder,"new")
    return publish(root,meta,folder,"start",{},info)


def checkout(root,revision):
    meta=read(root/"history.json")
    if meta["revision"]!=revision:
        raise ValueError("Stale revision. Call bw_history before writing.")
    record=next(v for v in meta["versions"] if v["id"]==meta["head"])
    source=file_at(root,record)
    state=source.parent/"state.json"
    if sha(state)!=record["state_sha256"]:
        raise ValueError("Stored state was edited")
    return meta,source,read(state)


@mcp.tool(annotations=RO)
def bw_history(session:str,limit:int=15)->dict:
    """Current revision, checkpoint IDs, disk use and recent failures. Does not change scenes."""
    root=session_root(session)
    meta=read(root/"history.json")
    count=max(1,min(limit,200))
    attempts=sorted(root.glob("*/failure.json"),key=lambda p:p.stat().st_mtime)
    return dict(**summary(meta),temporary_days=meta.get("temporary_days"),recent=meta["versions"][-count:],
                checkpoint_bytes=sum(r["bytes"] for r in meta["versions"]),
                failures=[read(p) for p in attempts[-3:]],directory=str(root))


@mcp.tool()
def bw_apply(session:str,revision:str,label:str,blocks:list[dict[str,str]],
             require:list[str]|None=None,protect_deletions:bool=True,timeout:int=120,quality:dict|None=None)->dict:
    """Execute trusted bpy blocks [{"name":"model","code":"..."}] in one isolated Blender.
    Blocks share bpy, scene, JSON state (persists on success), result (optional JSON) and variables.
    quality accepts required_objects, allow_missing_textures, maximum_ground_gap + ground_objects, minimum_visibility + target. resolve(uuid) finds managed objects. Raise or assert to reject. No external side effects are undone. Only use trusted code.
    """
    return apply_blocks(session, revision, label, blocks, require, protect_deletions, timeout, quality, isolate=True)


def apply_blocks(session, revision, label, blocks, require=None, protect_deletions=True,
                 timeout=120, quality=None, *, isolate):
    if not 1<=len(blocks)<=100 or any(not b.get('name') or not b.get("code") for b in blocks):
        raise ValueError("Provide 1–100 named code blocks")
    for block in blocks:
        compile(block["code"],block["name"],"exec")
    root=session_root(session)
    with lock(root):
        meta,source,state=checkout(root,revision)
        folder=root/uid()
        folder.mkdir()
        try:
            response=run(folder,"apply",source,timeout,isolate=isolate,quality=quality or {},blocks=blocks,state=state,require=require or [],
                         protect_deletions=protect_deletions)
            checkout(root,revision)
            if quality and "minimum_visibility" in quality:
                from offline import review
                threshold=quality["minimum_visibility"]
                if not 0<=threshold<=1 or not quality.get("target"):raise ValueError("Expected target and threshold 0..1")
                output=BASE.parent/"renders"/"codex-visual"/("gate-"+uid())
                output.mkdir(parents=True)
                with review(folder/"scene.blend",BLENDER) as offline:
                    verdict=offline("sight","capture",dict(view="visibility",target=quality["target"],
                        group=None,auto_group=True,camera=None,frame=None,size=quality.get("size",512),
                        paths=[str(output/(k+".png")) for k in ["isolated","visible","comparison"]]))
                from maintenance import record
                record(output)
                dump(folder/"visibility.json",verdict)
                response["quality"]["visible_fraction"]=verdict["visible_fraction"]
                if verdict["visible_fraction"]<threshold:
                    raise ValueError(f"Visibility {verdict['visible_fraction']} below {threshold}, report {folder/'visibility.json'}")
            changes=response["changes"]
            report=publish(root,meta,folder,label,response["state"],response["after"])
        except Exception as exc:
            # Candidate was never published; retain reports but not a full rejected scene.
            if (root/"history.json").exists() and not any(v["id"]==folder.name for v in read(root/"history.json")["versions"]):
                (folder/"scene.blend").unlink(missing_ok=True)
            failure=dict(label=label,revision=revision,error=str(exc)[-2200:],log=str(folder/"blender.log"))
            dump(folder/"failure.json",failure)
            raise RuntimeError(f"No commit. Parent revision {revision}. {failure['error']}") from exc
        report.update(worker_pid=response["pid"],quality=response["quality"],identity=response["identity"],changes={k:dict(count=len(v),names=v[:40]) for k,v in changes.items()},
                      full_report=str(folder/"answer.json"),steps=response["steps"],result=response["result"])
        return report


@mcp.tool()
def bw_restore(session:str,revision:str,checkpoint:str)->dict:
    """Move the branch head to an existing checkpoint. Later versions remain available."""
    root=session_root(session)
    with lock(root):
        meta,_,_=checkout(root,revision)
        target=next((v for v in meta["versions"] if v["id"]==checkpoint),None)
        if not target:
            raise ValueError("Unknown checkpoint")
        path=file_at(root,target)
        if sha(path.parent/"state.json")!=target["state_sha256"]:
            raise ValueError("Checkpoint state was edited")
        meta.update(head=target["id"],revision=uid())
        dump(root/"history.json",meta)
        return summary(meta)


@mcp.tool(annotations=RO,structured_output=False)
def bw_preview(session:str,revision:str,size:int=880):
    """Read a staged checkpoint through its camera. Returns 2-sample CPU Cycles PNG, not final shading."""
    root=session_root(session)
    if not 128<=size<=1600:raise ValueError("Preview size 128..1600")
    with lock(root),tempfile.TemporaryDirectory(dir=root) as work:
        _,src,_=checkout(root,revision)
        info=run(Path(work),"preview",src,timeout=75,size=min(size,480) if pool.free_mb()<3000 else size)
        data=(Path(work)/"preview.png").read_bytes()
        return [json.dumps(info,ensure_ascii=False),Image(data=data,format="png")]


@mcp.tool()
def bw_export(session:str,revision:str,destination:str)->dict:
    """Write a new .blend with Blender-relative paths remapped. Never overwrites a file."""
    root=session_root(session)
    dest=Path(destination)
    if not dest.is_absolute() or dest.suffix.lower()!=".blend" or dest.exists():
        raise ValueError("Choose a new absolute .blend destination")
    dest=dest.resolve()
    if dest.is_relative_to(STORE):
        raise ValueError("Export outside the checkpoint store")
    dest.parent.mkdir(exist_ok=True,parents=True)
    with lock(root):
        meta,src,_=checkout(root,revision)
        with tempfile.TemporaryDirectory(dir=dest.parent) as work:
            # Copy must be remapped relative to the final directory, not the temporary subdirectory.
            tmp=dest.with_name(".bw-"+uid()+".blend")
            try:
                info=run(Path(work),"export",src,export=str(tmp))
                checkout(root,revision)
                if os.name=="nt":
                    tmp.rename(dest)
                else:
                    os.link(tmp,dest)
            finally:
                tmp.unlink(missing_ok=True)
    return dict(file=str(dest),sha256=sha(dest),checkpoint=meta["head"],scene=info)


