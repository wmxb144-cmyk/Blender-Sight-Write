# SPDX-License-Identifier: GPL-3.0-or-later
import bpy,bmesh,math
from mathutils import Matrix,Vector
from mathutils.bvhtree import BVHTree
from pathlib import Path

def repair():
    output={}
    for name in names:
        o=scene.objects[name]
        if o.type!="MESH" or o.library or o.data.library or o.data.shape_keys or o.data.users!=1:
            raise ValueError("Requires editable single-user mesh without shape keys: "+name)
        mesh=o.data
        flip=options.get("negative_scale") and min(o.scale)<0
        if flip:
            if o.children or o.constraints or o.modifiers or o.animation_data:raise ValueError("Complex transform")
            mesh.transform(Matrix.Diagonal([*o.scale,1]))
            o.scale=(1,1,1)
        bm=bmesh.new()
        try:
            bm.from_mesh(mesh)
            n=len(bm.verts)
            dist=options.get("weld",0)
            if dist>0:bmesh.ops.remove_doubles(bm,verts=list(bm.verts),dist=dist)
            if options.get("loose"):
                bmesh.ops.delete(bm,geom=[e for e in bm.edges if not e.link_faces],context='EDGES')
                bmesh.ops.delete(bm,geom=[v for v in bm.verts if not v.link_edges],context='VERTS')
            sides=options.get("hole_sides",0)
            if sides:
                if not 3<=sides<=12:raise ValueError("hole_sides: 3 to 12")
                bmesh.ops.holes_fill(bm,edges=[e for e in bm.edges if e.is_boundary],sides=sides)
            if options.get("normals",True):bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces))
            output[name]=dict(before=n,after=len(bm.verts),boundary=sum(e.is_boundary for e in bm.edges))
            bm.to_mesh(mesh)
            mesh.update()
        finally:bm.free()
    return output

def ground():
    dg=bpy.context.evaluated_depsgraph_get()
    def vertices(name):
        o=scene.objects[name].evaluated_get(dg)
        if o.type!="MESH":raise ValueError("Mesh required")
        return [o.matrix_world@v.co for v in o.data.vertices],o.data
    support=options.get("support")
    if support:
        if support in names:raise ValueError("Support cannot move")
        points,data=vertices(support)
        tree=BVHTree.FromPolygons(points,[p.vertices[:] for p in data.polygons])
        z=max(p.z for p in points)+1
    result={}
    for name in names:
        o=scene.objects[name]
        if o.constraints or o.animation_data or o.parent or o.library:raise ValueError("Use unconstrained root meshes")
        points,_=vertices(name)
        if support:
            gaps=[]
            for p in points:
                hit=tree.ray_cast(Vector((p.x,p.y,z)),Vector((0,0,-1)))[0]
                if hit is not None:gaps.append(hit.z-p.z)
            if not gaps:raise ValueError("No vertical contact")
            dz=max(gaps)
        else:dz=options.get("ground_z",0)-min(p.z for p in points)
        result[name]=dz+options.get("lift",0)
        o.location.z+=result[name]
    return result

def reference():
    path=Path(options["image"])
    if not path.is_absolute() or not path.is_file():raise ValueError("Absolute reference image required")
    image=bpy.data.images.load(str(path),check_existing=True)
    obj=bpy.data.objects.new(options.get("name","BW Reference"),None)
    scene.collection.objects.link(obj)
    obj.empty_display_type="IMAGE"
    obj.data=image
    obj.empty_display_size=options["width"]*max(image.size)/image.size[0]
    obj.empty_image_offset=(-.5,-.5)
    obj.location=options.get("center",[0,0,0])
    a=math.pi/2
    obj.rotation_euler={"front":(a,0,0),"right":(a,0,a),"top":(0,0,0)}[options.get("view","front")]
    obj.show_empty_image_perspective=False
    obj.show_empty_image_orthographic=True
    obj.empty_image_depth="BACK"
    obj.color[3]=options.get("opacity",.6)
    return dict(name=obj.name,width=options["width"])
