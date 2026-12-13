# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only mesh audit. Source indices are editable; physical checks use evaluated surfaces."""
import bpy
import bmesh
import math
import os
import statistics
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from collections import defaultdict
from bpy_extras.object_utils import world_to_camera_view

sc = bpy.context.scene
dg = bpy.context.evaluated_depsgraph_get()
P = _BS_P
profile = P.get("profile", "model")
eps = float(P.get("tolerance", 1e-5))
limit = int(P.get("triangle_limit", 150000))
deep=bool(P.get("deep"))
uv_cap=160000 if deep else 60000
surface_cap=180000 if deep else 80000
contact_scope=set(P.get("contact_with") or [])
intended={frozenset(pair) for pair in P.get("expected_contacts") or []}
for name in contact_scope.union(*(set(pair) for pair in intended)):
    if not sc.objects.get(name):
        raise ValueError("Unknown contact object: "+name)
if any(len(pair)!=2 for pair in intended):
    raise ValueError("Contact pairs require two distinct object names")
contact_results=[]
uv_metrics={}

if not (0 < eps <= 0.1 and limit > 0 and profile in ("model","blockout","asset")):
    raise ValueError("Invalid profile or thresholds")


def locate(point):
    out = {"world": [round(x,6) for x in point]}
    if sc.camera and sc.camera.data.type in {"PERSP","ORTHO"}:
        p = world_to_camera_view(sc,sc.camera,point)
        if p.z>0 and 0<=p.x<=1 and 0<=p.y<=1:
            out["camera_xy_top_left"] = [round(p.x,5),round(1-p.y,5)]
    return out


def uv_area(points):
    return abs(sum(a.x*b.y-a.y*b.x for a,b in zip(points,points[1:]+points[:1]))) * .5


def intersects_batch(coords,pairs):
    """Positive-area triangle intersection using all six edge normals, in float64."""
    import numpy as np
    pair=np.asarray(pairs,dtype=np.int32)
    a,b=coords[pair[:,0]],coords[pair[:,1]]
    intersects=np.ones(len(pair),dtype=bool)
    for src,other in ((a,b),(b,a)):
        direction=np.where((src[:,1,0]-src[:,0,0])*(src[:,2,1]-src[:,0,1]) >
                           (src[:,1,1]-src[:,0,1])*(src[:,2,0]-src[:,0,0]),1.,-1.)
        for k in range(3):
            start=src[:,k]
            dx,dy=(src[:,(k+1)%3]-start).T
            side=dx[:,None]*(other[:,:,1]-start[:,1,None])-dy[:,None]*(other[:,:,0]-start[:,0,None])
            intersects &= np.max(side*direction[:,None],axis=1)>1e-13
    return intersects


def audit_uv(obj,mesh,report,skipped):
    layer = mesh.uv_layers.active
    if not layer:
        report("missing_uv","review")
        return
    if len(mesh.loop_triangles)>uv_cap:
        skipped.append(f"UV: {len(mesh.loop_triangles)} triangles > {uv_cap}")
        return
    tris, indices, ratios = [],[],[]
    for tri in mesh.loop_triangles:
        uv = [layer.data[i].uv.copy() for i in tri.loops]
        area = uv_area(uv)
        if area < 1e-12:
            report("collapsed_uv","review",tri.polygon_index)
            continue
        pts = [obj.matrix_world @ mesh.vertices[i].co for i in tri.vertices]
        sides = [((uv[i]-uv[i-1]).length / max((pts[i]-pts[i-1]).length,1e-9)) for i in range(3)]
        if max(sides) > 4*max(min(sides),1e-9):
            report("uv_edge_stretch","review",tri.polygon_index)
        surface = (pts[1]-pts[0]).cross(pts[2]-pts[0]).length*.5
        if surface>1e-12:
            ratios.append((area/surface,tri.polygon_index))
        tris.append(uv)
        indices.append(tri.polygon_index)
    if ratios:
        med = statistics.median(x for x,_ in ratios)
        for value,face in ratios:
            if value < med/16 or value > med*16:
                report("uv_density_outlier","review",face)
    # Geometrically identical triangles share all comparisons, including reversed winding.
    import numpy as np
    unique={}
    for tri,face in zip(tris,indices):
        unique.setdefault(tuple(sorted((v.x,v.y) for v in tri)),[]).append(face)
    tris=[list(map(Vector,key)) for key in unique]
    groups=list(unique.values())
    for group in groups:
        if len(group)>1:
            report("uv_overlap_pairs","review",group[:2],amount=len(group)*(len(group)-1)//2)
    coords=np.asarray(list(unique),dtype=np.float64)
    bounds = sorted((min(p.x for p in t),max(p.x for p in t),min(p.y for p in t),
                     max(p.y for p in t),i) for i,t in enumerate(tris))
    # Sweep on x, indexed on y. Keep intervals that cross bucket borders in every touched bucket.
    # Pairs are owned by the lowest common bucket, so none are lost or counted twice.
    if not bounds:
        return
    bins=max(4,min(512,int(math.sqrt(len(bounds)))))
    low_y=min(b[2] for b in bounds)
    scale=bins/max(max(b[3] for b in bounds)-low_y,1e-12)
    active=defaultdict(list)
    budget=2000000 if deep else 250000
    metrics={"triangles":len(indices),"unique_shapes":len(bounds),"max_multiplicity":max(map(len,groups)),
             "candidate_pairs":0,"x_processed":0,"pair_unit":"unique triangle shape pair"}
    pending=[]
    def flush():
        if not pending:
            return
        matches=intersects_batch(coords,pending)
        for j in np.flatnonzero(matches):
            a,b=pending[j]
            report("uv_overlap_pairs","review",[groups[a][0],groups[b][0]],amount=len(groups[a])*len(groups[b]))
        pending.clear()
    uv_metrics[obj.name]=metrics
    # Handle long UV seams separately. A single large triangle can span the entire water grid.
    # Evaluate separating axes in vector batches rather than visiting every grid cell it covers.
    low,high=coords.min(axis=1),coords.max(axis=1)
    span=np.maximum(1e-10,high.max(axis=0)-low.min(axis=0))
    wide=np.max((high-low)/span,axis=1)>.06 if len(bounds)>2048 else np.zeros(len(bounds),bool)
    metrics["long_shapes"]=int(wide.sum())
    metrics["long_candidates"]=0
    if wide.any():
        weights=np.asarray([len(g) for g in groups],dtype=np.int64)
        numbers=np.arange(len(groups))
        sides=np.roll(coords,-1,axis=1)-coords
        orientation=np.sign(sides[:,0,0]*sides[:,1,1]-sides[:,0,1]*sides[:,1,0])
        nx=-sides[:,:,1]*orientation[:,None]
        ny=sides[:,:,0]*orientation[:,None]
        intercept=-(nx*coords[:,:,0]+ny*coords[:,:,1])
        lower,upper=low.T.copy(),high.T.copy()
        # Each pair with two long shapes belongs to the lower index.
        for i in np.flatnonzero(wide):
            idx=np.flatnonzero((~wide | (numbers>i)) & (lower[0]<high[i,0]) & (upper[0]>low[i,0]) &
                               (lower[1]<high[i,1]) & (upper[1]>low[i,1]))
            metrics["long_candidates"]+=len(idx)
            if metrics["long_candidates"]>(75000000 if deep else 3000000):
                skipped.append("UV: long triangle candidate ceiling")
                return
            # Reject against the longest edge first, particularly effective for narrow seams.
            for k in np.argsort(-(nx[i]**2+ny[i]**2)):
                if not len(idx):
                    break
                a,b,c=nx[i,k],ny[i,k],intercept[i,k]
                possible=np.zeros(len(idx),bool)
                for m in range(3):
                    possible |= a*coords[idx,m,0]+b*coords[idx,m,1]+c>1e-13
                idx=idx[possible]
            for k in range(3):
                if not len(idx):
                    break
                a,b,c=nx[idx,k],ny[idx,k],intercept[idx,k]
                possible=np.zeros(len(idx),bool)
                for x,y in coords[i]:
                    possible |= a*x+b*y+c>1e-13
                idx=idx[possible]
            if len(idx):
                report("uv_overlap_pairs","review",[groups[i][0],groups[idx[0]][0]],
                       amount=int(weights[i]*weights[idx].sum()))
            metrics["x_processed"]+=1
    for left,right,lo,hi,i in bounds:
        if wide[i]:
            continue
        first=int((lo-low_y)*scale)
        last=int((hi-low_y)*scale)
        for key in range(first,last+1):
            bucket=[entry for entry in active[key] if entry[0]>left]
            for _,low,high,other,other_start in bucket:
                if key!=max(first,other_start) or low>=hi or lo>=high:
                    continue
                if metrics["candidate_pairs"]>=budget:
                    flush()
                    skipped.append(f"UV overlaps: reached {budget} 2D candidates")
                    return
                metrics["candidate_pairs"]+=1
                pending.append((i,other))
                if len(pending)>=16384:
                    flush()
            bucket.append((right,lo,hi,i,first))
            active[key]=bucket
        metrics["x_processed"]+=1
    flush()


def missing_images(tree,visited):
    if not tree or tree in visited:
        return
    visited.add(tree)
    for node in tree.nodes:
        if node.type in {"TEX_IMAGE","TEX_ENVIRONMENT"}:
            image = node.image
            if not image:
                yield node.name
            elif image.source in {"FILE","MOVIE"} and not image.packed_file:
                if not os.path.isfile(bpy.path.abspath(image.filepath,library=image.library)):
                    yield image.name
        yield from missing_images(getattr(node,"node_tree",None),visited)


def inspect(obj):
    mesh = obj.data
    if obj.mode=='EDIT':
        raise ValueError(f"Leave edit mode for a consistent source audit: {obj.name}")
    ev = obj.evaluated_get(dg)
    bounds = [ev.matrix_world@Vector(c) for c in ev.bound_box]
    origin = sum(bounds,Vector())/8
    issues,skipped = {},[]
    def flag(kind,level="warning",index=None,world=None,amount=1):
        item = issues.setdefault(kind,dict(type=kind,level=level,count=0,examples=[]))
        item["count"]+=amount
        if len(item["examples"])<3:
            if world is None and kind in {"uv_edge_stretch","uv_density_outlier","collapsed_uv","uv_overlap_pairs"}:
                face_index = index[0] if isinstance(index,list) else index
                world = obj.matrix_world @ mesh.polygons[face_index].center
            item["examples"].append(dict(element=index, **locate(world if world is not None else origin)))
    source,final = len(mesh.loop_triangles),len(ev.data.loop_triangles)
    if final > limit:
        flag("over_triangle_budget","review")
    if final>max(source*8,10000):
        flag("modifier_growth","review")
    if any(abs(abs(x)-1)>1e-5 for x in obj.scale):
        flag("unapplied_scale","review")
    if obj.matrix_world.to_3x3().determinant()<0:
        flag("mirrored_transform","review")
    if not obj.material_slots and profile!="blockout":
        flag("no_material","review")
    for i,slot in enumerate(obj.material_slots):
        if not slot.material:
            flag("empty_material_slot","warning",i)
        else:
            for name in missing_images(slot.material.node_tree,set()):
                flag("missing_image","warning",name)
    if not final:
        flag("empty_surface")
    if len(mesh.vertices)>350000 or source>500000:
        skipped.append("Detailed topology and UV above source limit")
    else:
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bm.transform(obj.matrix_world)
            bm.normal_update()
            for vert in bm.verts:
                if not vert.link_edges:
                    flag("loose_vertex","warning",vert.index,vert.co)
                elif not vert.is_manifold and not vert.is_boundary:
                    flag("non_manifold_vertex","warning",vert.index,vert.co)
            duplicate = bmesh.ops.find_doubles(bm,verts=list(bm.verts),dist=eps)["targetmap"]
            for v in duplicate:
                flag("coincident_vertex","review",v.index,v.co)
            closed=True
            for edge in bm.edges:
                pt=(edge.verts[0].co+edge.verts[1].co)*.5
                if not edge.is_manifold:
                    closed=False
                    if edge.is_boundary:
                        flag("open_edge","review" if profile!="asset" else "warning",edge.index,pt)
                    else:
                        flag("wire_edge" if edge.is_wire else "non_manifold_edge","warning",edge.index,pt)
                elif not edge.is_contiguous:
                    flag("inconsistent_winding","warning",edge.index,pt)
            found=set()
            for face in bm.faces:
                key=tuple(sorted(v.index for v in face.verts))
                if key in found:
                    flag("duplicate_face","warning",face.index,face.calc_center_median())
                found.add(key)
                if face.calc_area()<=eps**2:
                    flag("degenerate_face","warning",face.index,face.calc_center_median())
            if closed and bm.faces and bm.calc_volume(signed=True)<-eps**3:
                flag("negative_signed_volume","review")
        finally:
            bm.free()
        if profile!="blockout":
            audit_uv(obj,mesh,flag,skipped)
    if P.get("physical", False):
        physical(obj,ev,bounds,flag,skipped)
    return {"object":obj.name,"source_type":obj.type,"surface_type":"MESH","uv_work":uv_metrics.get(obj.name),"source_triangles":source,"evaluated_triangles":final,
            "modifiers":[m.name for m in obj.modifiers if m.show_viewport],
            "issues":list(issues.values()),"skipped":skipped}


def surface(obj):
    e = obj.evaluated_get(dg)
    mesh = e.data
    if len(mesh.loop_triangles)>surface_cap or len(mesh.vertices)>2*surface_cap:
        return None
    coords = [e.matrix_world @ v.co for v in mesh.vertices]
    tris = [tuple(t.vertices) for t in mesh.loop_triangles]
    if not tris:
        return None
    return BVHTree.FromPolygons(coords,tris,all_triangles=True),coords,tris


def penetrates(va,vb):
    from mathutils.geometry import intersect_ray_tri
    normal = (vb[1]-vb[0]).cross(vb[2]-vb[0]).normalized()
    for a,b in zip(va,va[1:]+va[:1]):
        if (a-vb[0]).dot(normal)*(b-vb[0]).dot(normal) < -eps**2:
            point=intersect_ray_tri(*vb,b-a,a,True)
            if point is not None:
                return point


def physical(obj,ev,bounds,flag,skipped):
    floor = P.get("ground_z")
    if floor is not None:
        gap=min(((ev.matrix_world@v.co).z for v in ev.data.vertices),default=float(floor))-float(floor)
        if abs(gap)>eps:
            flag("above_ground" if gap>0 else "below_ground","review",round(gap,6),min(bounds,key=lambda p:p.z))
    first=surface(obj)
    if not first:
        skipped.append(f"Surface: empty or over {surface_cap} triangles / {2*surface_cap} vertices")
        return
    a,verts,faces=first
    candidates=0
    for other in sc.objects:
        if contact_scope and other.name not in contact_scope:
            continue
        if other==obj or other.type!="MESH" or not other.visible_get():
            continue
        oe=other.evaluated_get(dg)
        bds=[oe.matrix_world @ Vector(c) for c in oe.bound_box]
        if any(max(p[i] for p in bds)<min(p[i] for p in bounds) or
               min(p[i] for p in bds)>max(p[i] for p in bounds) for i in range(3)):
            continue
        candidates+=1
        if candidates>(200 if deep else 40):
            skipped.append(f"Surface: reached {candidates-1} adjacent meshes")
            break
        second=surface(other)
        if not second:
            skipped.append("No surface or above mesh limit: "+other.name)
            continue
        b,v2,f2=second
        pairs=a.overlap(b)
        if pairs:
            expected=frozenset((obj.name,other.name)) in intended
            # One polygon pair may contain several intersecting triangulated face pairs.
            ta,tb=ev.data.loop_triangles,oe.data.loop_triangles
            contacts=len({(ta[i].polygon_index,tb[j].polygon_index) for i,j in pairs})
            contact_results.append(dict(pair=[obj.name,other.name],triangle_pairs=len(pairs),polygon_pairs=contacts,expected=expected))
            if expected:
                continue
        for i,j in pairs[:2000]:
            v=[verts[k] for k in faces[i]]
            w=[v2[k] for k in f2[j]]
            pt=penetrates(v,w)
            if pt is None:
                pt=penetrates(w,v)
            if pt is not None:
                flag("possible_surface_crossing","review",other.name,pt)
                break
        else:
            if len(pairs)>2000:
                skipped.append("Surface pair limit: "+other.name)


def curve_audit(obj):
    # Curves have no editable mesh topology/UV. Report the evaluated surface and transform separately.
    ev=obj.evaluated_get(dg)
    problems=[]
    with evaluated_surface(ev) as mesh:
        count=len(mesh.loop_triangles) if mesh else 0
    if ev.matrix_world.to_3x3().determinant()<0:
        problems.append(dict(type="mirrored_transform",level="review",count=1))
    if not count:
        problems.append(dict(type="empty_evaluated_surface",level="review",count=1))
    if count>limit:
        problems.append(dict(type="over_triangle_budget",level="review",count=1))
    return dict(object=obj.name,source_type=obj.type,surface_type="MESH" if count else None,
                evaluated_triangles=count,issues=problems,skipped=[],
                scope="evaluated surface + transform only; mesh topology, UV and physical tests not applied")


roots=P.get("objects")
pool=surfaces(sc,roots) if roots else [o for o in sc.objects if o.type in SURFACES]
hidden=[o.name for o in pool if not o.visible_get()]
set_hidden=set(hidden)
targets=pool if roots or P.get("include_hidden") else [o for o in pool if o.name not in set_hidden]
targets.sort(key=lambda o:o.name)
if not targets:
    raise ValueError("No geometry in selected scope")
offset=int(P.get("offset",0))
batch=int(P.get("batch_size",64))
if not 0<=offset<len(targets) or not 1<=batch<=128:
    raise ValueError("Invalid audit page")
page=targets[offset:offset+batch]
reports=[]
for obj in page:
    reports.append(inspect(obj) if obj.type=="MESH" else curve_audit(obj))
gaps=[dict(object=r["object"],reason=r["skipped"]) for r in reports if r["skipped"]]
end=offset+len(page)
coverage=dict(requested=len(targets),hidden_in_scope=len(hidden),hidden_excluded=len(pool)-len(targets),
              hidden_examples=hidden[:20],source_types=dict(Counter(o.type for o in targets)),
              tested=len(reports),page_types=dict(Counter(o.type for o in page)),offset=offset,
              next_offset=end if end<len(targets) else None,not_in_page=len(targets)-len(page),
              issue_objects_by_level={level:sum(any(i["level"]==level for i in r["issues"]) for r in reports)
                                      for level in ("warning","review")},
              checks_by_type=dict(Counter(i["type"] for r in reports for i in r["issues"])),
              partial=gaps,deep=deep,physical=bool(P.get("physical")),contact_with=sorted(contact_scope),
              uv_triangle_limit=uv_cap,surface_triangle_limit=surface_cap,
              scope="Non-mesh sources: evaluated surface and transform only. Mesh physical checks use mesh pairs.",
              retry="Set offset=next_offset for next page. For limits, request affected names with deep=true and contact_with.")
result={"coverage":coverage,"complete":not gaps and len(page)==len(targets),
        "page_complete":not gaps,"contacts":contact_results,"coordinates":XY_NOTE,
        "profile":profile,"objects":reports,"frame":sc.frame_current_final,
        "scene":sc.name,"tested":len(reports),"issue_groups":sum(len(o["issues"]) for o in reports)}
