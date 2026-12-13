# SPDX-License-Identifier: GPL-3.0-or-later
"""Live operations. Called exclusively from the Blender main-thread timer."""
import bpy,json,hashlib,uuid
from pathlib import Path
import numpy as np

def digest(obj):
    h=hashlib.sha256()
    data=obj.data
    h.update(str((obj.session_uid,obj.name,tuple(tuple(r) for r in obj.matrix_world),
                  getattr(data,'session_uid',None),obj.get("_bw_uuid"),obj.hide_render,
                  [(m.name,m.type) for m in obj.modifiers], [c.session_uid for c in obj.users_collection])).encode())
    if obj.type=="MESH":
        for seq,attr,n,dtype in [(data.vertices,"co",3,"f"),(data.loops,"vertex_index",1,"i"),(data.edges,"vertices",2,"i")]:
            buf=np.empty(len(seq)*n,dtype=dtype)
            seq.foreach_get(attr,buf)
            h.update(buf)
    return h.hexdigest()

def simple(o):
    return (o.type=="MESH" and o.data.users==1 and not any([o.library,o.data.library,o.parent,
        o.children,o.modifiers,o.constraints,o.animation_data,o.data.animation_data,o.data.shape_keys,
        o.vertex_groups,o.particle_systems]) and all(s.link=='DATA' for s in o.material_slots))

def sync(p,store):
    src=Path(p["path"]).resolve()
    if not src.is_relative_to(store.resolve()/"sessions") or src.name!="scene.blend":raise ValueError("Bad source")
    with src.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=p["sha"]:raise ValueError("Checkpoint changed")
    scene=bpy.context.scene
    objects=p['objects']
    cols=p['collections']
    with bpy.data.libraries.load(str(src),link=False) as (available,wanted):
        missing=(set(objects)-set(available.objects))|(set(cols)-set(available.collections))
        if missing:raise ValueError("Missing: "+str(missing))
    collisions=[n for n in objects if bpy.data.objects.get(n)]
    plan=dict(objects=objects,collections=cols,mode=p['mode'],object_conflicts=collisions,
              collection_conflicts=[n for n in cols if bpy.data.collections.get(n)],
              blocked=[n for n in collisions if not simple(bpy.data.objects[n]) or n not in scene.objects],
              guards={n:digest(bpy.data.objects[n]) for n in collisions},source=p['sha'],
              scene=scene.session_uid,frame=scene.frame_current,patch_kind="sync")
    key=hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
    if not p.get('confirm'):return dict(plan,confirm=key)
    if p['confirm']!=key:raise ValueError('Sync plan changed')
    swap=p['mode']=='mesh_data'
    if swap and (cols or plan['blocked'] or len(collisions)!=len(objects)):raise ValueError("Only same-name static single-user meshes can swap data")
    old={}
    new={}
    wrapper=None
    backups=[]
    before={o.session_uid for o in bpy.data.objects}
    try:
        with bpy.data.libraries.load(str(src),link=False) as (_,to):
            to.objects=list(objects)
            to.collections=list(cols)
        if not all(to.objects+to.collections):raise ValueError('Append incomplete')
        if swap:
            for name,o in zip(objects,to.objects):
                if not simple(o):raise ValueError("Unsupported source relationships: "+name)
            for name,o in zip(objects,to.objects):
                dst=scene.objects[name]
                prev=dst.data
                backups.append((dst,prev,prev.use_fake_user))
                old[name]=dict(uid=prev.session_uid,fake=prev.use_fake_user)
                prev.use_fake_user=True
                dst.data=o.data
                bpy.data.objects.remove(o,do_unlink=True)
        else:
            wrapper=bpy.data.collections.new("BW_"+p["patch_id"])
            for c in to.collections:wrapper.children.link(c)
            for o in to.objects:
                if o not in list(wrapper.all_objects):wrapper.objects.link(o)
            seen=set()
            for o in list(wrapper.all_objects):
                if o.session_uid in before:raise ValueError("Existing object reused")
                if o.parent and o.parent not in list(wrapper.all_objects):raise ValueError("Include parent or append its collection")
                if not o.library:
                    if o.get("_bw_uuid"):o["_bw_source_uuid"]=o["_bw_uuid"]
                    o["_bw_uuid"]=uuid.uuid4().hex
            scene.collection.children.link(wrapper)
        bpy.context.view_layer.update()
        edited=[scene.objects[n] for n in objects] if swap else list(wrapper.all_objects)
        new={o.name:digest(o) for o in edited}
        return dict(scene=scene.session_uid,guards=new,old=old,wrapper=wrapper.name if wrapper else None,
                    wrapper_uid=wrapper.session_uid if wrapper else None,mode=p['mode'])
    except BaseException:
        for dst,prev,fake in backups:
            dst.data=prev
            prev.use_fake_user=fake
        if wrapper:bpy.data.collections.remove(wrapper)
        raise

def revert(p):
    scene=bpy.context.scene
    if scene.session_uid!=p['scene']:raise ValueError('Scene changed')
    if any(n not in scene.objects or digest(scene.objects[n])!=d for n,d in p['guards'].items()):
        raise ValueError('Conflict: synchronized object changed')
    if p['wrapper']:
        c=scene.collection.children.get(p["wrapper"])
        if not c or c.session_uid!=p["wrapper_uid"] or set(c.all_objects.keys())!=set(p["guards"]):
            raise ValueError('Collection changed')
        scene.collection.children.unlink(c)
    else:
        by_id={m.session_uid:m for m in bpy.data.meshes}
        if not all(v["uid"] in by_id for v in p["old"].values()):raise ValueError('Backup missing')
        for n,v in p['old'].items():
            obj=scene.objects[n]
            obj.data=by_id[v['uid']]
            obj.data.use_fake_user=v['fake']
    bpy.context.view_layer.update()
    return dict(reverted=True)

def execute(p):
    scene=bpy.context.scene
    before={o.session_uid:o.name for o in bpy.data.objects}
    code=compile(p['code'],'<trusted live>','exec')
    if not bpy.context.preferences.edit.use_global_undo or not bpy.ops.ed.undo_push.poll():
        raise ValueError("Enable global undo")
    if 'FINISHED' not in bpy.ops.ed.undo_push(message="Before BW live"):raise ValueError('No undo point')
    try:
        ns=dict(bpy=bpy,scene=scene)
        exec(code,ns)
        bpy.context.view_layer.update()
        after={o.session_uid:o.name for o in bpy.data.objects}
        removed=[before[k] for k in before.keys()-after.keys()]
        if removed and p["protect"]:raise ValueError("Protected objects deleted: "+str(removed[:20]))
        result=dict(created=[after[k] for k in after.keys()-before.keys()],removed=removed,result=ns.get("result"))
        json.dumps(result,allow_nan=False)
        if 'FINISHED' not in bpy.ops.ed.undo_push(message="BW live"):raise RuntimeError("Undo point failed")
        return result
    except BaseException as exc:
        bpy.ops.ed.undo_push(message="Rejected BW live")
        if not bpy.ops.ed.undo.poll() or "FINISHED" not in bpy.ops.ed.undo():
            raise RuntimeError("Inspect scene immediately: undo failed") from exc
        raise
