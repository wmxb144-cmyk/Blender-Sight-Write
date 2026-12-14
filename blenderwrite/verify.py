# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from contextlib import AsyncExitStack

base=Path(__file__).resolve().parent
project=base.parent
from paths import blender_binary
blender=blender_binary()
os.environ["BW_BLENDER"]=str(blender)


async def check(pid, short):
    async with AsyncExitStack() as stack:
        async def client(*args):
            param=StdioServerParameters(command=sys.executable,args=["-B",*map(str,args)],
                     env={k:os.environ[k] for k in ("SIGHT_COMPACT","BW_BLENDER","APPDATA","LOCALAPPDATA","SystemRoot","TEMP","TMP","USERPROFILE","ProgramFiles","PATH") if k in os.environ})
            rd,wr=await stack.enter_async_context(stdio_client(param))
            c=await stack.enter_async_context(ClientSession(rd,wr))
            result=await c.initialize()
            if args[-1]=="sight":
                import re
                names={tool.name for tool in (await c.list_tools()).tools}
                instructions=result.instructions or ""
                mentioned=set(re.findall(r"blender_[a-z_]+",instructions))
                assert {"blender_observe","blender_branch"} <= mentioned <= names, instructions
                assert ("Compact mode" in instructions)==short
                assert ("blender_detail" in instructions)!=short
                print("PASS instructions",len(names))
            return c
        w=await client(dest/"server.py")
        os.environ["SIGHT_COMPACT"]="1" if short else "0"
        s=await client(dest/"adapter.py","sight")
        assert len((await s.list_tools()).tools)==(6 if short else 13) and len((await w.list_tools()).tools)==14
        async def call(c,tool_name,image=False,**kw):
            r=await c.call_tool(tool_name,kw)
            assert not r.isError,str(r.content)[:1300]
            if image:
                assert any(i.type=="image" and i.data.startswith("iVBOR") for i in r.content)
                return json.loads(r.content[0].text)
            return json.loads(r.content[0].text)
        a,b=await asyncio.gather(call(w,"bw_connection"),call(s,"blender_visual_status"))
        assert a["pid"]==pid==b["pid"]
        print("PASS same PID",pid,"session",a["session"],flush=True)
        params=dict(view="viewport",max_size=448)
        view=await s.call_tool("blender_observe",dict(method="capture_view",options=params)) if short else await s.call_tool("blender_capture_view",params)
        assert not view.isError,str(view.content)[:1500]
        import base64,struct
        meta=json.loads(view.content[0].text)
        png=base64.b64decode(view.content[-1].data)
        assert meta['method']=='viewport_offscreen' and struct.unpack(">II",png[16:24])==(meta['width'],meta['height'])
        assert max(meta['width'],meta['height'])<=448
        if os.getenv("VIEWPORT_SAMPLE"):Path(os.environ["VIEWPORT_SAMPLE"]).write_bytes(png)
        print("PASS native viewport",meta["width"],meta["height"],len(png))
        for method,kind,params in [
            ("camera_contact_sheet","camera_frames",{"frames":[1,2],"tile_size":256}),
            ("inspect_object","object",{"object_name":"Cube","tile_size":256})]:
            response=await (s.call_tool("blender_observe",dict(method=method,options=params))
                            if short else s.call_tool("blender_"+method,params))
            assert not response.isError,str(response.content)[:900]
            assert any(x.type=="image" for x in response.content)
            dirs=list((root/"renders"/"codex-visual").glob(kind+"-*/.sight-cache.json"))
            assert len(dirs)==(2 if short else 1),dirs
            for marker in dirs:
                manifest=json.loads(marker.read_bytes())
                assert "sheet.png" in manifest and len(manifest)==(3 if kind=="camera_frames" else 4)
            print("PASS managed",kind)
        if short:
            assert not a["trusted_live_exec"]
            t=await call(w,"bw_live_status")
            assert (await w.call_tool("bw_live_exec",dict(token=t["token"],code="result=1"))).isError
            print("PASS default exec disabled")
            subprocess.run([sys.executable,"-B",dest/"adapter.py","disconnect"],check=True)
            await asyncio.sleep(.6)
            assert (await w.call_tool("bw_connection",{})).isError
            print("PASS disconnect")
            return
        await call(s,"blender_observe",image=True,method="capture_view",options={"view":"viewport","max_size":320})
        print("PASS unified observe")
        q=await call(w,"bw_live_status",names=["Cube"])
        bad=await w.call_tool("bw_live_patch",dict(token=q["token"],changes={"Cube":{"lens":50}}))
        assert bad.isError and "Unsupported property for Cube: lens" in bad.content[0].text, bad
        print("PASS field validation")
        changes={"Cube":{"location":[1,0,0]}}
        p=await call(w,"bw_live_patch",token=q["token"],changes=changes)
        assert p["after"]["objects"]["Cube"]["values"]["location"]==[1,0,0]
        assert (await w.call_tool("bw_live_patch",dict(token=q["token"],changes=changes))).isError
        await call(s,"blender_capture_view",image=True,view="camera",max_size=320)
        await call(s,"blender_check",subject=["Cube"],frames=[1])
        r=await call(w,"bw_live_revert",patch_id=p["patch_id"])
        assert r["objects"]["Cube"]["values"]["location"]==[0,0,0]
        print("PASS live patch, conflict, Sight PNG, check, revert",flush=True)
        t=await call(w,"bw_live_status")
        start=await call(w,"bw_begin",live_token=t["token"])
        sid=start["session"]
        edit=await call(w,"bw_apply",session=sid,revision=start["revision"],label="test",quality=dict(minimum_visibility=.01,target="Cube",size=320),
                        blocks=[dict(name="cube",code="bpy.ops.mesh.primitive_cube_add(location=(3,0,0))")])
        assert edit["changes"]["created"]["count"]==1
        assert edit["quality"]["visible_fraction"]>=.01
        fail=dict(session=sid,revision=edit["revision"],label="reject",blocks=[dict(name="noop",code="pass")],quality={"ground_objects":["Cube"],"maximum_ground_gap":0.01})
        assert (await w.call_tool("bw_apply",fail)).isError
        print("PASS visibility threshold and rejected ground gap")
        async def template(action,options,rev=edit["revision"]):
            return await call(w,"bw_template",session=sid,revision=rev,action=action,options=options,objects=["Cube"])
        pack=await template("white_pack",dict(frames=6,size=160,fps=6))
        print("PASS MP4",Path(pack["movie"]).stat().st_size)
        repair=await template("repair",dict(weld=.00001,loose=True))
        ground=await template("ground",dict(ground_z=0),repair["revision"])
        code="o=scene.objects['Cube']; key=o['_bw_uuid'];o.name='Renamed';assert resolve(key)==o; bpy.ops.mesh.primitive_plane_add(size=10,location=(0,0,-2))"
        custom=await call(w,"bw_apply",session=sid,revision=ground["revision"],label="uuid",blocks=[dict(name="uuid",code=code)],protect_deletions=False)
        assert custom["identity"]["Renamed"]==ground["identity"]["Cube"]
        bvh=await call(w,"bw_template",session=sid,revision=custom["revision"],action="ground",objects=["Renamed"],options={"support":"Plane"})
        assert abs(bvh["result"]["Renamed"]+2)<.001
        print("PASS UUID and BVH")
        ref=await template("reference",dict(image=pack["images"][0],width=4),bvh["revision"])
        assert repair["worker_pid"]==ground["worker_pid"]
        print("PASS templates & worker",repair["worker_pid"])
        restored=await call(w,"bw_restore",session=sid,revision=ref["revision"],checkpoint=edit["head"])
        prune=dict(session=sid,revision=restored["revision"],keep_last=1,milestones=[repair["head"]])
        plan=await call(w,"bw_prune",**prune)
        assert ground["head"] in plan["remove"] and repair["head"] not in plan["remove"]
        edit["revision"]=(await call(w,"bw_prune",confirm=plan["confirm"],**prune))["new_revision"]
        print("PASS pruning")
        assert b["sight_version"]=="2.3.1"
        spec=dict(session=sid,revision=edit["revision"],collections=["Collection"],mode="append",token=t["token"])
        plan=await call(w,"bw_sync_to_live",**spec)
        sync=await call(w,"bw_sync_to_live",**spec,confirm=plan["confirm"])
        assert len(sync["objects"])>=3
        assert (await call(w,"bw_live_revert",patch_id=sync["patch_id"]))["reverted"]
        print("PASS collection")
        for mode in ["append","mesh_data"]:
            spec=dict(session=sid,revision=edit["revision"],objects=["Cube"],mode=mode,token=t["token"])
            plan=await call(w,"bw_sync_to_live",**spec)
            sync=await call(w,"bw_sync_to_live",**spec,confirm=plan["confirm"])
            assert (await call(w,"bw_live_revert",patch_id=sync["patch_id"]))["reverted"]
            print("PASS sync",mode)
        q=await call(w,"bw_live_status",names=["Camera","Light","Cube"])
        p=await call(w,"bw_live_patch",token=q["token"],changes={"Camera":{"shift_x":0.1,"dof.focus_distance":4},"Light":{"light_color":[0.4,0.6,0.8]},"Cube":{"hide_viewport":True,"roughness":.2,"metallic":.3,"base_color":[.3,.3,.3,1]}})
        await call(w,"bw_live_revert",patch_id=p["patch_id"])
        print("PASS extended patch")
        r=await call(w,"bw_live_exec",token=t["token"],code="bpy.ops.mesh.primitive_uv_sphere_add()")
        assert r["created"]
        assert (await w.call_tool("bw_live_exec",dict(token=t["token"],code="bpy.data.objects.remove(scene.objects['Cube'],do_unlink=True)"))).isError
        await call(w,"bw_live_status",names=["Cube"])
        print("PASS live execute and deletion undo")
        prior=None
        for name,params in [("capture_view",{"view":"viewport","max_size":320}),("audit",{"objects":["Cube"]}),("detail",{"object_name":"Cube","size":320}),("visibility",{"target":"Cube","size":320})]:
            started=time.monotonic()
            tag=await call(s,"blender_branch",image=name!="audit",session=sid,revision=edit["revision"],tool="blender_"+name,arguments=params)
            assert tag["reused"] == bool(prior) and (not prior or prior==tag["worker_pid"])
            prior=tag["worker_pid"]
            print("PASS branch",name,prior,round(time.monotonic()-started,2),flush=True)
        clean=await call(w,"bw_apply",session=sid,revision=edit["revision"],label="dirty",blocks=[dict(name="state",code="import sys,builtins; sys.path.append('bw_dirty'); builtins.bw_dirty=True")])
        test=await call(w,"bw_apply",session=sid,revision=clean["revision"],label="clean",blocks=[dict(name="clean",code="import sys,builtins; assert 'bw_dirty' not in sys.path and not hasattr(builtins,'bw_dirty')")])
        assert test["worker_pid"]!=clean["worker_pid"]
        edit["revision"]=test["revision"]
        other=await call(s,"blender_branch",session=sid,revision=edit["revision"],tool="blender_visual_status")
        assert other["worker_pid"]!=prior and not other["reused"]
        print("PASS script isolation and checkpoint switch")
        await call(w,"bw_preview",image=True,session=sid,revision=edit["revision"])
        await call(w,"bw_export",session=sid,revision=edit["revision"],destination=str(root/"copy.blend"))
        await call(w,"bw_restore",session=sid,revision=edit["revision"],checkpoint=start["head"])
        await call(w,"bw_history",session=sid)
        print("PASS snapshot, edit, preview, export, restore, history",flush=True)


with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    dest=root/"blenderwrite"
    dest.mkdir()
    for f in base.glob("*.py"):
        shutil.copy2(f,dest/f.name)
    shutil.copytree(project/"sight",root/"sight",ignore=shutil.ignore_patterns("__pycache__"))
    os.environ["LOCALAPPDATA"]=str(root/"local")
    fixture=root/"fixture.py"
    fixture.write_text("""import bpy,runpy
from pathlib import Path
root=Path(__file__).resolve().parent
import sys
sys.path.insert(0,str(root/"blenderwrite"))
import blenderwrite_panel as panel
panel.register()
assert hasattr(bpy.types,"BW_PT_link")
panel.unregister()
print("PASS panel registration")
assert not any("dsh" in k.module.lower() for k in bpy.context.preferences.addons)
mat=bpy.data.materials.new("Verification")
mat.use_nodes=True
bpy.data.objects["Cube"].data.materials.clear()
bpy.data.objects["Cube"].data.materials.append(mat)
file="connect.py" if (root/"safe").exists() else "connect_trusted.py"
for _ in range(2):runpy.run_path(str(root/"blenderwrite"/file))
def finish():
    if (root/"finish").exists():
        bpy.ops.wm.quit_blender()
        return None
    return .15
bpy.app.timers.register(finish)
""")
    startup=subprocess.STARTUPINFO()
    startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
    for short in [False,True]:
        (root/"finish").unlink(missing_ok=True)
        if short:(root/"safe").touch()
        proc=subprocess.Popen([blender,"--factory-startup","--disable-autoexec","--python-exit-code","1","--python",fixture],
                              startupinfo=startup,stdin=subprocess.DEVNULL)
        try:
            for _ in range(300):
                if proc.poll() is not None:raise RuntimeError("Test instance exited")
                if any(json.loads(p.read_bytes())["pid"]==proc.pid for p in (root/"local").rglob("active.json")):break
                time.sleep(.1)
            else:raise TimeoutError("No Write connection")
            asyncio.run(check(proc.pid,short))
        finally:
            (root/"finish").touch()
            try:proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    print("PASS BlenderWrite 2.1 without DSH")
