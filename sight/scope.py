# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared object resolution for the embedded Blender scripts, concatenated by capture_runtime.py."""
import bpy
from collections import Counter
from contextlib import contextmanager
from mathutils import Vector

SURFACES = {"MESH", "CURVE", "FONT", "SURFACE"}
XY_NOTE = "Normalized top-left (x right, y down); boxes are [left, top, right, bottom]."


def resolve(sc, name):
    """Prefer a scene object to a collection. collection: is unambiguous."""
    ob = None if name.startswith("collection:") else sc.objects.get(name)
    if ob:
        return [ob, *ob.children_recursive]
    key = name.removeprefix("collection:")
    col = sc.collection if key == sc.collection.name else None
    if not col:
        col = next((c for c in sc.collection.children_recursive if c.name == key), None)
    if not col:
        raise ValueError(f"No object or collection in the active scene named {name!r}")
    return list(col.all_objects)


def surfaces(sc, names):
    return list({o.name:o for n in names for o in resolve(sc,n) if o.type in SURFACES}.values())


def membership(sc, names, groups=None, auto_group=True):
    """A child is related to its nearest controller, never automatically to a whole collection."""
    targets = surfaces(sc,names)
    roots = list(groups or [])
    if auto_group and not groups:
        for n in names:
            obj = sc.objects.get(n)
            if not obj or obj.type == 'EMPTY':
                continue
            parent = obj.parent
            while parent and parent.type != "EMPTY":
                parent = parent.parent
            if parent:
                roots.append(parent.name)
    roots = list(dict.fromkeys(roots))
    members = {o.name for o in targets}
    if roots:
        members.update(o.name for o in surfaces(sc,roots))
    if not targets:
        raise ValueError("No supported geometry in the target")
    return targets,members,dict(roots=roots,automatic=bool(auto_group and not groups and roots),
        members=len(members),member_types=dict(Counter(sc.objects[n].type for n in members)),
        target_types=dict(Counter(o.type for o in targets)))


@contextmanager
def evaluated_surface(ev):
    # Never keep temporary evaluated meshes alive after the request.
    if ev.type == "MESH":
        yield ev.data
    else:
        mesh = ev.to_mesh()
        try:
            yield mesh
        finally:
            ev.to_mesh_clear()


def points_of(ev):
    if ev.type == "MESH":
        return [Vector(c) for c in ev.bound_box] if ev.data.vertices else []
    with evaluated_surface(ev) as mesh:
        return [v.co.copy() for v in mesh.vertices] if mesh else []


def projection_points(ev,mvp):
    transform = mvp @ ev.matrix_world
    for v in points_of(ev):
        pt=transform @ v.to_4d()
        if pt.w>0 and -pt.w<=pt.z<=pt.w:
            yield (.5+.5*pt.x/pt.w,.5-.5*pt.y/pt.w)


def scene_box(ev):
    pts = [ev.matrix_world @ v for v in points_of(ev)]
    if not pts:
        return None
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    if ev.type!="MESH":
        pts = [Vector((x,y,z)) for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])]
    return lo,hi,pts


def record_hits(sc, dg, cam, points, target, members, *, vertices=False, detail=True):
    """Keep the v2 0.05 BU endpoint margin for box probes. Feature rays reach the actual surface."""
    from bpy_extras.object_utils import world_to_camera_view
    cpos = cam.matrix_world.translation.copy()
    fwd = (cam.matrix_world.to_3x3() @ Vector((0,0,-1))).normalized()
    counts=Counter()
    hits={k:Counter() for k in ("internal","external","target","behind")}
    trace=[]
    for index,point in enumerate(points):
        xy = world_to_camera_view(sc,cam,point)
        origin = cpos if cam.data.type=="PERSP" else point-fwd*(point-cpos).dot(fwd)
        d = point-origin
        name=None
        tag="miss"
        if not (0<=xy.x<=1 and 0<=xy.y<=1 and cam.data.clip_start<=xy.z<=cam.data.clip_end):
            tag="outside"
        elif d.length>1e-6:
            if vertices:
                ok,point_hit,_,_,other,_=sc.ray_cast(dg,origin,d)
            else:
                ok,point_hit,_,_,other,_=sc.ray_cast(dg,origin,d.normalized(),distance=max(0,d.length-.05))
            if ok:
                name = other.original.name
                tag = "target" if name in target else "internal" if name in members else "external"
                if vertices and tag!="target" and (point_hit-origin).length > d.length+1e-4:
                    tag="behind"
                hits[tag][name]+=1
        counts[tag]+=1
        if detail:
            trace.append(dict(index=index,xy=[round(xy.x,6),round(1-xy.y,6)],hit=name,kind=tag))
    n=len(points)
    return {"total":n, "counts":{k:counts[k] for k in ("target","internal","external","behind","outside","miss")},
            "by":{k:dict(v) for k,v in hits.items()},"external_fraction":round(counts["external"]/n,6) if n else None,
            **({"points":trace} if detail else {})}


def critical_hits(sc,dg,cam,names,members,details):
    results={}
    for name in names:
        obj=sc.objects.get(name)
        if not obj or obj.type not in SURFACES:
            raise ValueError("Name an individual feature mesh or curve: "+name)
        ev=obj.evaluated_get(dg)
        with evaluated_surface(ev) as m:
            if not m or not m.vertices:
                raise ValueError("No surface for "+name)
            count=len(m.vertices)
            step=max(1,(count+1023)//1024)
            points=[ev.matrix_world @ m.vertices[i].co for i in range(0,count,step)]
        item=record_hits(sc,dg,cam,points,{name},members,vertices=True,detail=details)
        item.update(vertex_count=count,vertex_stride=step)
        results[name]=item
    return results
