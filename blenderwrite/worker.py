# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs only in an isolated background Blender. Reload input on each task."""
import bpy
import sys, json, os, hashlib, traceback
from pathlib import Path
import numpy as np

folder = Path(sys.argv[-1])
request = json.loads((folder / 'request.json').read_text('utf8'))
scene = bpy.context.scene


def brief():
    sc = bpy.context.scene
    return dict(scene=sc.name, objects=len(sc.objects), meshes=len(bpy.data.meshes),
                materials=len(bpy.data.materials), frame=sc.frame_current_final,
                camera=sc.camera.name if sc.camera else None)


def inventory():
    """Use stable object names and numeric mesh content rather than pointer identity."""
    cache, out = {}, {}
    for o in bpy.context.scene.objects:
        m = o.data
        if o.type == "MESH" and m not in cache:
            h = hashlib.blake2b(digest_size=16)
            for items, key, width, dtype in [(m.vertices,"co",3,np.float32),(m.edges,"vertices",2,np.int32),
                    (m.loops,"vertex_index",1,np.int32),(m.polygons,"loop_start",1,np.int32),
                    (m.polygons,"material_index",1,np.int32)]:
                if len(items):
                    a = np.empty(len(items)*width,dtype=dtype)
                    items.foreach_get(key,a)
                    h.update(a)
            cache[m] = h.hexdigest()
        slots = [(s.material.name,tuple(s.material.diffuse_color)) if s.material else None for s in o.material_slots]
        values = (o.type,tuple(map(tuple,o.matrix_world)),o.hide_render,o.hide_viewport,
                  o.parent.name if o.parent else None, getattr(m,'name',None),
                  getattr(m,'energy',None),getattr(m,'lens',None),
                  cache.get(m),slots,[(mod.name,mod.type,mod.show_viewport) for mod in o.modifiers])
        out[o.name]=hashlib.sha256(repr(values).encode()).hexdigest()
    return out


def difference(a,b):
    return dict(created=sorted(b.keys()-a.keys()),removed=sorted(a.keys()-b.keys()),
                updated=sorted(k for k in a.keys()&b.keys() if a[k]!=b[k]))


def save():
    target=Path(request.get('export',folder/'scene.blend'))
    bpy.context.preferences.filepaths.save_version=0
    status=bpy.ops.wm.save_as_mainfile(filepath=str(target),copy=True,relative_remap=True,
                                       compress=True,check_existing=True)
    if 'FINISHED' not in status or not target.exists():
        raise RuntimeError("Blender did not write a complete checkpoint")


def preview():
    sc=bpy.context.scene
    if not sc.camera:
        raise ValueError("Set a camera before requesting a preview")
    r=sc.render
    r.engine='CYCLES'
    sc.cycles.device='CPU'
    sc.cycles.samples=2
    sc.cycles.max_bounces=2
    sc.cycles.use_denoising=True
    r.use_compositing=False
    r.use_sequencer=False
    r.use_border=False
    r.use_multiview=False
    r.image_settings.file_format='PNG'
    r.image_settings.color_mode='RGB'
    r.image_settings.color_depth='8'
    factor=request.get("size",880)/max(r.resolution_x,r.resolution_y)
    r.resolution_percentage=100
    r.resolution_x=max(4,round(r.resolution_x*factor))
    r.resolution_y=max(4,round(r.resolution_y*factor))
    r.filepath="//preview.png"
    if "FINISHED" not in bpy.ops.render.render(write_still=False):
        raise RuntimeError('Workbench preview failed')
    bpy.data.images['Render Result'].save_render(filepath=str(folder/'preview.png'),scene=sc)


def run():
    expected=request.get("expected_source")
    if expected and (not bpy.data.filepath or Path(bpy.data.filepath).resolve()!=Path(expected).resolve()):
        raise ValueError("Blender did not open the requested file")
    mode=request["mode"]
    if mode=="pack":
        import runpy
        return runpy.run_path(str(Path(__file__).with_name("pack.py")))["make"](folder,request)
    if mode=="preview":
        preview()
        return brief()
    if mode=="new":
        bpy.ops.wm.read_factory_settings(use_empty=True)
    if mode!="apply":
        save()
        return brief()
    import uuid
    assigned={}
    def identify():
        for o in sorted(bpy.data.objects,key=lambda x:x.session_uid):
            if o.library or o.override_library:continue
            k=o.get("_bw_uuid")
            if not isinstance(k,str) or not k or (k in assigned and assigned[k]!=o.session_uid):
                k=uuid.uuid4().hex
                o["_bw_uuid"]=k
            assigned[k]=o.session_uid
    identify()
    before=inventory()
    original=brief()
    def resolve(identity):
        matches=[o for o in bpy.data.objects if o.get("_bw_uuid")==identity and not o.library]
        if len(matches)!=1:raise ValueError("Unknown or duplicate object UUID")
        return matches[0]
    env={"bpy":bpy,"resolve":resolve,"scene":bpy.context.scene,"state":request["state"],"__name__":"blenderwrite"}
    phases=[]
    for index,block in enumerate(request["blocks"],1):
        label=block['name']
        print("WRITE STEP",index,label,flush=True)
        (folder/'progress.txt').write_text(f"{index}/{len(request['blocks'])} {label}",encoding='utf8')
        exec(compile(block["code"],f"<stage {index}: {label}>","exec"),env)
        bpy.context.view_layer.update()
        phases.append(dict(name=label,**brief()))
    sc=bpy.context.scene
    missing=[n for n in request["require"] if not sc.objects.get(n)]
    if missing:
        raise ValueError("Missing required objects: "+str(missing))
    identify()
    q=request.get("quality",{})
    unknown=set(q)-{"maximum_ground_gap","ground_z","ground_objects","allow_missing_textures","minimum_visibility","target","size","required_objects"}
    if unknown:raise ValueError("Unknown quality field: "+str(unknown))
    report={}
    if any(n not in sc.objects for n in q.get("required_objects",[])):raise ValueError("Missing quality target")
    if q.get("allow_missing_textures") is False:
        absent=[i.name for i in bpy.data.images if i.source=="FILE" and not i.packed_file and not Path(bpy.path.abspath(i.filepath,library=i.library)).is_file()]
        if absent:raise ValueError("Missing textures: "+str(absent[:20]))
        report["missing_textures"]=0
    if "maximum_ground_gap" in q:
        from mathutils import Vector
        names=q.get("ground_objects") or request["require"]
        if not names:raise ValueError("Specify ground_objects")
        dg=bpy.context.evaluated_depsgraph_get()
        for name in names:
            o=sc.objects[name].evaluated_get(dg)
            gap=min((o.matrix_world@v.co).z for v in o.data.vertices)-q.get("ground_z",0)
            if abs(gap)>q["maximum_ground_gap"]:raise ValueError(f"{name} ground gap {gap}")
            report[name]=gap
    changes=difference(before,inventory())
    if request["protect_deletions"] and changes["removed"]:
        raise ValueError("Object names disappeared (rename or delete): "+str(changes["removed"][:20]))
    if bpy.context.mode!="OBJECT":
        raise ValueError("Return to OBJECT mode before committing")
    state=env["state"]
    if not isinstance(state,dict) or len(json.dumps(state,allow_nan=False))>524288:
        raise ValueError("state must be a JSON object under 512 KiB")
    reply=dict(pid=os.getpid(),quality=report,identity={o.name:o.get("_bw_uuid") for o in list(sc.objects)[:40]},before=original,after=brief(),changes=changes,steps=phases,
               state=state,result=env.get("result"))
    json.dumps(reply,allow_nan=False)
    save()
    return reply


try:
    payload=dict(ok=True,data=run())
except BaseException:
    payload=dict(ok=False,error=traceback.format_exc()[-4000:])
(folder/"answer.tmp").write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False),encoding='utf8')



