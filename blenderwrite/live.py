# SPDX-License-Identifier: GPL-3.0-or-later
"""Property patches with typed, guarded RNA targets."""
import bpy, os, hashlib, json, math
from pathlib import Path

FIELDS={"location":3,"scale":3,"rotation_euler":3,"hide_render":0,
        "color":4,"lens":1,"energy":1,"hide_viewport":0,"shift_x":1,"shift_y":1,
        "clip_start":1,"clip_end":1,"dof.focus_distance":1,"light_color":3,
        "shadow_soft_size":1,"angle":1,"base_color":4,"roughness":1,"metallic":1}
sc=bpy.context.scene
req=_bw_request
objects={}
targets={}
props={}
for name in sorted(req.get("names",[])):
    ob=sc.objects.get(name)
    if not ob:
        raise ValueError("Missing in active scene: "+name)
    objects[name]=ob
    fields={}
    for key,count in FIELDS.items():
        owner,attr=ob,key
        if key in {"lens","shift_x","shift_y","clip_start","clip_end","dof.focus_distance"}:
            if ob.type!="CAMERA":continue
            owner=ob.data
            if key.startswith("dof."):owner,attr=owner.dof,"focus_distance"
        elif key in {"energy","light_color","shadow_soft_size","angle"}:
            if ob.type!="LIGHT":continue
            owner=ob.data
            if key=="light_color":attr="color"
            if not hasattr(owner,attr):continue
        elif key in {"base_color","roughness","metallic"}:
            mat=ob.active_material
            if not mat or not mat.use_nodes or not mat.node_tree:continue
            nodes=[n for n in mat.node_tree.nodes if n.type=="BSDF_PRINCIPLED"]
            if len(nodes)!=1:continue
            owner=nodes[0].inputs[key.replace("_"," ").title()]
            if owner.is_linked:continue
            attr="default_value"
        targets[name,key]=(owner,attr)
        value=getattr(owner,attr)
        fields[key]=list(value) if count>1 else value
    props[name]=dict(material=getattr(ob.active_material,"session_uid",None),values=fields,uid=ob.session_uid,kind=ob.type,
                     rotation=ob.rotation_mode,parent=ob.parent.name if ob.parent else None,
                     data_uid=getattr(ob.data,"session_uid",None))


def current():
    for name,record in props.items():
        for key in record["values"]:
            value=getattr(*targets[name,key])
            record["values"][key]=list(value) if FIELDS[key]>1 else value
    body=dict(pid=os.getpid(),file=bpy.data.filepath,scene=sc.name,scene_uid=sc.session_uid,
              frame=sc.frame_current_final,objects=props)
    body["token"]=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    return body


result=current()
if req["op"]!="status":
    if req["token"]!=result["token"]:
        raise ValueError("Conflict: scene, frame, object or protected value changed. Inspect again.")
    if bpy.context.mode!="OBJECT" or (bpy.context.screen and bpy.context.screen.is_animation_playing):
        raise ValueError("Pause playback and switch to Object mode first")
    if req["op"]=="snapshot":
        dest=Path(req["path"])
        if dest.exists() or dest.suffix!=".blend":
            raise ValueError("Expected an unused .blend target")
        status=bpy.ops.wm.save_as_mainfile(filepath=str(dest),copy=True,relative_remap=True,compress=True)
        if "FINISHED" not in status or not dest.is_file():
            raise RuntimeError("No snapshot written")
        result=current()
    elif req["op"]=="patch":
        todo=[]
        for name,changes in req["changes"].items():
            ob=objects[name]
            if not changes:
                raise ValueError("Empty edit")
            for key,value in changes.items():
                if (name,key) not in targets:
                    raise ValueError("Unsupported property for "+name+": "+key)
                target,attr=targets[name,key]
                data=target.id_data
                if attr=="default_value" and (ob.active_material.users>1 or ob.data.users>1 or ob.active_material.library or ob.active_material.animation_data):
                    raise ValueError("Shared, linked or animated material")
                if data.library or target.is_property_readonly(attr):
                    raise ValueError("Linked or read-only property")
                if key=="rotation_euler" and ob.rotation_mode in {"QUATERNION","AXIS_ANGLE"}:
                    raise ValueError("Object uses a different rotation representation")
                if data!=ob and attr!="default_value" and data.users>1:
                    raise ValueError("Shared light/camera data. Make single-user in a branch first.")
                if data.animation_data or (key in {"location","rotation_euler","scale"} and ob.constraints):
                    raise ValueError("Animated or constrained target; edit in a branch instead")
                n=FIELDS[key]
                if n==0:
                    if type(value) is not bool:
                        raise ValueError("hide_render requires a boolean")
                else:
                    arr=value if n>1 else [value]
                    if not isinstance(arr,list) or len(arr)!=n or not all(type(x) in (int,float) and math.isfinite(x) for x in arr):
                        raise ValueError("Wrong arity or invalid number: "+key)
                    if key in {"location","scale","rotation_euler"} and hasattr(ob,"lock_"+key.split("_")[0]):
                        lock=getattr(ob,"lock_"+key.split("_")[0])
                        if any(locked and value[i]!=getattr(ob,key)[i] for i,locked in enumerate(lock)):
                            raise ValueError("Locked transform axis")
                todo.append((target,attr,key,props[name]["values"][key],value))
        applied=[]
        try:
            for target,attr,key,old,value in todo:
                applied.append((target,attr,old))
                setattr(target,attr,value)
            bpy.context.view_layer.update()
            for target,attr,key,old,value in todo:
                got=getattr(target,attr)
                pairs=zip(got,value) if FIELDS[key]>1 else [(got,value)]
                if not all(math.isclose(a,b,rel_tol=1e-6,abs_tol=1e-7) for a,b in pairs):
                    raise ValueError("Blender clamped or changed "+key)
            result=current()
        except BaseException:
            for target,key,old in reversed(applied):
                setattr(target,key,old)
            bpy.context.view_layer.update()
            raise
