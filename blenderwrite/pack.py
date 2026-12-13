# SPDX-License-Identifier: GPL-3.0-or-later
"""Render a frozen, evaluated copy in a separate scene."""
import bpy, math
from mathutils import Vector

def make(folder,req):
    opt=req['options']
    frames=int(opt.get("frames",72))
    size=int(opt.get("size",640))
    fps=int(opt.get("fps",24))
    if not (4<=frames<=240 and 128<=size<=1600 and size%2==0 and 1<=fps<=60):
        raise ValueError("Expected 4..240 frames, even size 128..1600 and fps 1..60")
    origin=bpy.context.scene
    dg=bpy.context.evaluated_depsgraph_get()
    sc=bpy.data.scenes.new("BW pack")
    gray=bpy.data.materials.new("Neutral")
    gray.diffuse_color=(.68,.7,.74,1)
    low=Vector((1e15,)*3)
    high=-low
    def add(name,data):
        obj=bpy.data.objects.new(name,data)
        sc.collection.objects.link(obj)
        return obj
    for name in req['names']:
        src=origin.objects[name].evaluated_get(dg)
        mesh=bpy.data.meshes.new_from_object(src,depsgraph=dg)
        if not mesh.vertices:raise ValueError("No geometry: "+name)
        mesh.materials.clear()
        mesh.materials.append(gray)
        o=add(name,mesh)
        mesh.transform(src.matrix_world)
        if src.matrix_world.to_3x3().determinant()<0:mesh.flip_normals()
        mesh.update()
        for vert in mesh.vertices:
            v=vert.co
            for j in range(3):
                low[j]=min(low[j],v[j])
                high[j]=max(high[j],v[j])
    center=(high+low)*.5
    length=max((high-low).length,.001)
    print("PACK",low,high,length,flush=True)
    camera=add("Camera",bpy.data.cameras.new("Ortho"))
    sc.camera=camera
    camera.data.type="ORTHO"
    camera.data.ortho_scale=length*1.12
    camera.data.clip_start=length*.001
    camera.data.clip_end=length*10
    world=bpy.data.worlds.new("Studio")
    sc.world=world
    world.color=(.45,.45,.45)
    for d,e in [((3,-4,6),3),((-3,2,4),1.6)]:
        light=add("Sun",bpy.data.lights.new("Sun","SUN"))
        light.data.energy=e
        light.data.angle=.3
        light.rotation_euler=(-Vector(d)).to_track_quat("-Z","Y").to_euler()
    r=sc.render
    r.engine="CYCLES"
    sc.cycles.samples=4
    sc.cycles.max_bounces=1
    sc.cycles.use_denoising=True
    r.resolution_x=r.resolution_y=size
    r.resolution_percentage=100
    r.fps=fps
    r.image_settings.file_format="PNG"
    r.image_settings.color_mode="RGB"
    def point(d):
        v=Vector(d).normalized()
        camera.location=center+v*length*2
        camera.rotation_euler=(-v).to_track_quat("-Z","Y").to_euler()
    files=[]
    for name,d in [("front",(0,-1,0)),("back",(0,1,0)),("right",(1,0,0)),("top",(0,0,1))]:
        point(d)
        r.filepath=bpy.path.relpath(str(folder/(name+".png")))
        bpy.ops.render.render(scene=sc.name,write_still=True)
        if not (folder/(name+".png")).exists():raise ValueError("PNG missing")
        files.append(str(folder/(name+".png")))
    sc.frame_start=1
    sc.frame_end=frames
    for i in range(frames):
        a=math.tau*i/frames
        point((math.sin(a),-math.cos(a),.32))
        for prop in ("location","rotation_euler"):camera.keyframe_insert(data_path=prop,frame=i+1)
    if hasattr(r.image_settings,"media_type"):r.image_settings.media_type="VIDEO"
    r.image_settings.file_format="FFMPEG"
    r.ffmpeg.format="MPEG4"
    r.ffmpeg.codec="H264"
    r.filepath=bpy.path.relpath(str(folder/"turntable.mp4"))
    bpy.ops.render.render(scene=sc.name,animation=True)
    movie=next(folder.glob("*.mp4"))
    with movie.open("rb") as f:
        if b"ftyp" not in f.read(32):raise ValueError("Invalid MP4")
    return dict(bounds=[list(low),list(high)],images=files,movie=str(movie),frames=frames,size=size,fps=fps)
