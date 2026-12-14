# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from write_api import (BASE, STORE, apply_blocks, checkout, dump, file_at, live_call,
                       lock, run, session_root, sha, uid)


def register(server):
    for tool in (bw_sync_to_live, bw_live_exec, bw_prune, bw_template):
        server.add_tool(tool)


def bw_sync_to_live(session:str,revision:str,token:str,objects:list[str]|None=None,
                    collections:list[str]|None=None,mode:str="append",confirm:str="")->dict:
    """First call previews conflicts. Repeat with returned confirm hash and no-name live status token.
    append creates independent variants. mesh_data swaps only the mesh of simple same-name objects."""
    objects,collections=objects or [],collections or []
    if not (objects or collections) or len(set(objects))!=len(objects) or len(set(collections))!=len(collections) or mode not in ("append","mesh_data"):
        raise ValueError("Expected distinct names and a valid mode")
    root=session_root(session)
    folder=STORE/"live"
    folder.mkdir(parents=True,exist_ok=True)
    with lock(root),lock(folder):
        meta,src,_=checkout(root,revision)
        key=uid()
        path=folder/(key+".json")
        if confirm:dump(path,dict(phase="pending",kind="sync",session=session,revision=revision))
        r=live_call("sync",path=str(src),sha=sha(src),objects=objects,collections=collections,
                    mode=mode,token=token,confirm=confirm,patch_id=key)
        if not confirm:return r
        dump(path,dict(phase="done",kind="sync",undo=r,connection=r["connection"]))
        return dict(patch_id=key,objects=list(r["guards"]),collection=r["wrapper"],mode=mode)

def bw_live_exec(token:str,code:str,protect_deletions:bool=True)->dict:
    """Trusted Python only. Requires local connect_trusted.py opt-in and fresh no-name status token.
    Undo is best-effort. Never use file operations, mode changes or external effects here."""
    compile(code,"<live>","exec")
    return live_call("execute",token=token,code=code,protect=protect_deletions)

def bw_prune(session:str,revision:str,keep_last:int=5,milestones:list[str]|None=None,
             budget_mb:int|None=None,confirm:str="")->dict:
    """Dry run by default. Pin checkpoint IDs permanently on confirm. Retain root, head, pins and last N.
    Optional soft disk budget. Only delete verified scene.blend data after confirmation."""
    if keep_last<1 or (budget_mb is not None and budget_mb<1):raise ValueError("Positive limits required")
    root=session_root(session)
    with lock(root):
        meta,_,_=checkout(root,revision)
        versions=meta["versions"]
        pins=set(meta.get("pins",[]))|set(milestones or [])
        if pins-{v["id"] for v in versions}:raise ValueError("Unknown milestone")
        keep=pins|{meta["head"],versions[0]["id"]}|{v["id"] for v in versions[-keep_last:]}
        size=sum(v["bytes"] for v in versions)
        remove=[]
        for v in versions:
            if budget_mb and size<=budget_mb*1048576:break
            if v["id"] not in keep:
                remove.append(v)
                size-=v["bytes"]
        plan=dict(session=session,revision=revision,pins=sorted(pins),remove=[v["id"] for v in remove],
                  reclaim=sum(v["bytes"] for v in remove),retained_bytes=size)
        key=hashlib.sha256(json.dumps(plan).encode()).hexdigest()
        if not confirm:return dict(plan,confirm=key)
        if confirm!=key:raise ValueError("Prune plan changed")
        paths=[file_at(root,v) for v in remove]
        if any(p.parent.is_symlink() or p.is_symlink() or p.resolve().parent.parent!=root.resolve() for p in paths):
            raise ValueError("Unexpected checkpoint path")
        meta.update(versions=[v for v in versions if v not in remove],pins=sorted(pins),revision=uid())
        dump(root/"history.json",meta)
        failed=[]
        for p in paths:
            try:p.unlink()
            except OSError:failed.append(str(p))
        return dict(**plan,new_revision=meta["revision"],undeleted=failed)

def bw_template(session:str,revision:str,action:str,objects:list[str],options:dict|None=None)->dict:
    """repair: weld, normals, loose, negative_scale, hole_sides. ground: support, ground_z, lift.
    reference: image, width, center, view. white_pack: size, frames, fps. See README."""
    options=options or {}
    if action not in ("repair","ground","reference","white_pack"):raise ValueError("Unknown action")
    if action!="reference" and not objects:raise ValueError("Specify objects")
    if action=="white_pack":
        root=session_root(session)
        with lock(root):
            _,src,_=checkout(root,revision)
            folder=STORE/"packs"/uid()
            folder.mkdir(parents=True)
            return run(folder,"pack",src,300,names=objects,options=options)
    code="names="+repr(objects)+"\noptions="+repr(options)+"\n"+(BASE/"templates.py").read_text("utf-8-sig")+"\nresult="+action+"()"
    return apply_blocks(session,revision,action,[dict(name=action,code=code)],isolate=False)

