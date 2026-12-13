# SPDX-License-Identifier: GPL-3.0-or-later
"""Matched camera passes. Geometry uses evaluated meshes and a shared projection."""
import bpy
import gpu
import numpy as np
import math
import os
import zlib
import struct
from pathlib import Path
from mathutils import Vector, Matrix
from gpu_extras.batch import batch_for_shader


def write_rgb(path,rgb):
    """Top row first, byte-exact RGB including object IDs."""
    def chunk(tag, payload):
        return struct.pack(">I",len(payload))+tag+payload+struct.pack(">I",zlib.crc32(tag+payload))
    h,w = rgb.shape[:2]
    scan = np.zeros((h,1+w*3),np.uint8)
    scan[:,1:] = np.ascontiguousarray(rgb[:,:,:3]).reshape(h,-1)
    with open(path,"xb") as file:
        file.write(bytes.fromhex("89504e470d0a1a0a"))
        file.write(chunk(b"IHDR", struct.pack(">IIBBBBB",w,h,8,2,0,0,0)))
        file.write(chunk(b"IDAT",zlib.compress(scan.tobytes(),3)))
        file.write(chunk(b"IEND",b""))


def camera_space(sc,dg,opt):
    camera = sc.objects.get(opt["camera"]) if opt.get("camera") else sc.camera
    if not camera or camera.type!="CAMERA" or camera.data.type not in {"PERSP","ORTHO"}:
        raise ValueError("Choose a perspective or orthographic camera in this scene")
    cam = camera.evaluated_get(dg)
    r = sc.render
    aspect = r.resolution_x*r.pixel_aspect_x/(r.resolution_y*r.pixel_aspect_y)
    proj = cam.calc_matrix_camera(dg,x=r.resolution_x,y=r.resolution_y,
                                  scale_x=r.pixel_aspect_x,scale_y=r.pixel_aspect_y)
    view = cam.matrix_world.normalized().inverted()
    return camera,view,proj,aspect


def rectangle(sc,dg,mvp,opt):
    """Normalized left, top, right, bottom. Keep an explicit box stable across comparisons."""
    if opt.get("box"):
        return opt["box"]
    if not opt.get("object_name"):
        return [0,0,1,1]
    points=[]
    included=[]
    skipped={}
    for o in surfaces(sc,[opt["object_name"]]):
        if not o.visible_get() or o.hide_render:
            skipped[o.name]="hidden in view or render"
            continue
        xy=list(projection_points(o.evaluated_get(dg),mvp))
        if not xy:
            skipped[o.name]="empty or clipped in depth"
            continue
        included.append(o.name)
        points.extend(xy)
    opt["focus_report"]={"included":included,"excluded":skipped,
                         "method":"evaluated mesh bounds and curve surface vertices"}
    if not points:
        raise ValueError("No projectable visible geometry: "+str(skipped)[:600])
    x,y=np.min(points,axis=0)
    right,bottom=np.max(points,axis=0)
    if x>=1 or y>=1 or right<=0 or bottom<=0:
        raise ValueError("Target is outside the frame")
    mx,my=max(.003,(right-x)*.12),max(.003,(bottom-y)*.12)
    if x-mx<=0 and y-my<=0 and right+mx>=1 and bottom+my>=1:
        opt["focus_report"]["full_frame_reason"]="Padded projected bounds cover the frame"
    return [float(max(0,x-mx)),float(max(0,y-my)),float(min(1,right+mx)),float(min(1,bottom+my))]


def crop_projection(proj, box):
    l,t,r,b = box
    return Matrix(((1/(r-l),0,0,(1-l-r)/(r-l)),(0,1/(b-t),0,(b+t-1)/(b-t)),
                   (0,0,1,0),(0,0,0,1))) @ proj


def dimensions(aspect,size):
    return max(1,round(size*min(1,aspect))),max(1,round(size*min(1,1/aspect)))


def read_pixels(buf,w,h,dtype):
    pixels=buf.texture_color.read()
    pixels.dimensions = w*h*4
    return np.asarray(pixels,dtype=dtype).reshape(h,w,4)[::-1].copy()


def solid_capture(area,region,view,proj,w,h,path):
    space = area.spaces.active
    shading,overlay = space.shading,space.overlay
    before = (shading.type,overlay.show_overlays)
    buf = gpu.types.GPUOffScreen(w,h)
    try:
        if shading.type != "SOLID":
            shading.type="SOLID"
        overlay.show_overlays=False
        buf.draw_view3d(bpy.context.scene,bpy.context.view_layer,space,region,view,proj,do_color_management=True)
        write_rgb(path,read_pixels(buf,w,h,np.uint8))
    finally:
        buf.free()
        overlay.show_overlays=before[1]
        if shading.type!=before[0]:
            shading.type=before[0]


def geometry(dg,view,info):
    """Use loop normals to preserve flat faces, smooth shading and custom normals."""
    chunks=[]
    count=0
    names={}
    for inst in dg.object_instances:
        ev=inst.object
        if ev.type not in SURFACES or not inst.show_self or ev.display_type in {"WIRE","BOUNDS"}:
            continue
        with evaluated_surface(ev) as mesh:
            if mesh is None:
                continue
            tris=len(mesh.loop_triangles)
            if not tris:
                continue
            count+=tris
            if count>2000000 or len(mesh.vertices)>2500000:
                raise ValueError("More than 2M visible triangles or 2.5M source vertices. Isolate a collection.")
            coords=np.empty((len(mesh.vertices),3),np.float32)
            mesh.vertices.foreach_get("co",coords.ravel())
            tri=np.empty((tris,3),np.int32)
            mesh.loop_triangles.foreach_get("vertices",tri.ravel())
            edges=np.empty((len(mesh.edges),2),np.int32)
            mesh.edges.foreach_get("vertices",edges.ravel())
            normals=np.empty((len(mesh.corner_normals),3),np.float32)
            mesh.corner_normals.foreach_get("vector",normals.ravel())
            loops=np.empty((tris,3),np.int32)
            mesh.loop_triangles.foreach_get("loops",loops.ravel())
            mv=view@inst.matrix_world
            normal_matrix=np.asarray(mv.to_3x3().inverted_safe().transposed(),np.float32)
            mat=np.asarray(mv,np.float32)
            points=coords @ mat[:3,:3].T + mat[:3,3]
            normals=normals@normal_matrix.T
            normals/=np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-12)
            name=ev.original.name
            names.setdefault(name,len(names)+1)
            chunks.append((points,tri,edges,normals[loops.ravel()],name))
    if not chunks:
        raise ValueError("No visible filled mesh surfaces in the view layer")
    info["triangles"]=count
    # Odd multiplier gives unique spread-out RGB codes until 2^24 IDs.
    return chunks,{n:tuple(((i*10368889)>>k)&255 for k in (16,8,0))
                   for i,n in enumerate(sorted(names),1)}


def draw_pass(chunks,palette,proj,w,h,kind):
    """Pack signed camera normals + positive axial distance into an RGBA float target."""
    hdr=kind=="attributes"
    buf=gpu.types.GPUOffScreen(w,h,format="RGBA32F" if hdr else "RGBA8")
    depth,mask,blend=gpu.state.depth_test_get(),gpu.state.depth_mask_get(),gpu.state.blend_get()
    try:
        with buf.bind(),gpu.matrix.push_pop(),gpu.matrix.push_pop_projection():
            gpu.state.depth_mask_set(True)
            gpu.state.depth_test_set("LESS_EQUAL")
            gpu.state.blend_set("NONE")
            gpu.state.active_framebuffer_get().clear(color=(0,0,0,0),depth=1)
            gpu.matrix.load_matrix(Matrix.Identity(4))
            gpu.matrix.load_projection_matrix(proj)
            shader=gpu.shader.from_builtin("SMOOTH_COLOR" if hdr else "UNIFORM_COLOR")
            for points,tri,edges,normals,name in chunks:
                if hdr:
                    pos=points[tri.ravel()]
                    color=np.column_stack((normals*.5+.5,-pos[:,2])).astype(np.float32)
                    batch=batch_for_shader(shader,"TRIS",{"pos":pos,"color":color})
                else:
                    c=tuple(v/255 for v in palette[name]) if kind=="id" else (.12,.16,.23)
                    shader.bind()
                    shader.uniform_float("color",(*c,1))
                    batch=batch_for_shader(shader,"TRIS",{"pos":points},indices=tri)
                batch.draw(shader)
            if kind=="wire":
                offset=proj.copy()
                for i in range(4):
                    offset[2][i]-=.000015*proj[3][i]
                gpu.matrix.load_projection_matrix(offset)
                shader.bind()
                shader.uniform_float("color",(.64,.92,1,1))
                for points,tri,edges,normals,name in chunks:
                    if len(edges):
                        batch_for_shader(shader,"LINES",{"pos":points},indices=edges).draw(shader)
        return read_pixels(buf,w,h,np.float32 if hdr else np.uint8)
    finally:
        gpu.state.depth_mask_set(mask)
        gpu.state.depth_test_set(depth)
        gpu.state.blend_set(blend)
        buf.free()


def ssao(depth,normals,proj):
    """Screen-space obscurance from neighbouring surface points in camera coordinates."""
    h,w=depth.shape
    yy,xx=np.mgrid[0:h,0:w].astype(np.float32)
    persp=abs(proj[3][2])>.5
    scale=depth if persp else np.ones_like(depth)
    x=((2*xx+1)/w-1-proj[0][3]+proj[0][2])*scale/proj[0][0]
    y=(1-(2*yy+1)/h-proj[1][3]+proj[1][2])*scale/proj[1][1]
    pts=np.stack((x,y,-depth),axis=-1)
    occ=np.zeros_like(depth)
    radius=np.maximum(1e-7,scale/abs(proj[0][0])*.36)
    for ring in [.006,.02,.055]:
        for i in range(8):
            angle=i*math.pi/4+ring*10
            dy,dx=round(math.sin(angle)*ring*min(w,h)),round(math.cos(angle)*ring*min(w,h))
            delta=np.roll(pts,(dy,dx),axis=(0,1))-pts
            dist=np.sqrt(np.sum(delta**2,axis=2))+1e-8
            dot=np.sum(normals*delta,axis=2)/dist
            valid=(xx-dx>=0)&(xx-dx<w)&(yy-dy>=0)&(yy-dy<h)&(np.roll(depth,(dy,dx),axis=(0,1))>0)
            occ+=np.where(valid,np.maximum(0,dot-.04)*np.maximum(0,1-dist/radius),0)
    return np.where(depth>0, np.clip(1-occ/6,.06,1),.14)


def render_preview(sc,camera,channel,path,w,h):
    """Render a disposable copy with no compositor or file output nodes. Replaces Render Result."""
    tmp=sc.copy()
    studio=None
    try:
        tmp.camera=camera
        r=tmp.render
        r.engine="CYCLES"
        tmp.cycles.device="CPU"
        tmp.cycles.samples=4
        tmp.cycles.max_bounces=3
        tmp.cycles.use_denoising=True
        r.use_compositing=False
        r.use_sequencer=False
        r.use_border=False
        r.use_multiview=False
        r.use_motion_blur=False
        r.resolution_x,r.resolution_y=w,h
        r.pixel_aspect_x=r.pixel_aspect_y=1
        r.resolution_percentage=100
        r.image_settings.file_format="PNG"
        r.image_settings.color_mode="RGB"
        r.image_settings.color_depth="8"
        r.filepath="//Sight-preview.png"
        r.use_file_extension=True
        if channel=="material":
            studio=bpy.data.worlds.new("Sight neutral")
            studio.use_nodes=True
            studio.node_tree.nodes.get("Background").inputs[0].default_value=(.8,.8,.8,1)
            tmp.world=studio
            for layer in tmp.view_layers:
                if hasattr(layer,"use_pass_combined"):
                    layer.use_pass_combined=True
        finished=bpy.ops.render.render(scene=tmp.name,write_still=False)
        if "FINISHED" in finished:
            bpy.data.images["Render Result"].save_render(filepath=str(path),scene=tmp)
        if "FINISHED" not in finished or not Path(path).is_file():
            raise RuntimeError("Preview render did not complete")
    finally:
        bpy.data.scenes.remove(tmp)
        if studio:
            bpy.data.worlds.remove(studio)


def passes(area,region,opt):
    sc=bpy.context.scene
    dg=bpy.context.evaluated_depsgraph_get()
    camera,view,proj,aspect=camera_space(sc,dg,opt)
    box=rectangle(sc,dg,proj@view,opt)
    w,h=dimensions(aspect*(box[2]-box[0])/(box[3]-box[1]),opt["size"])
    p=crop_projection(proj,box)
    channels=dict(zip(opt["channels"],opt["paths"],strict=True))
    info=dict(pid=os.getpid(),file=bpy.data.filepath,scene=sc.name,frame=sc.frame_current_final,camera=camera.name,
              projection=[round(x,6) for row in proj@view for x in row],box=box,width=w,height=h)
    info["coordinates"]=XY_NOTE
    if "focus_report" in opt:
        info["focus"]=opt["focus_report"]
    if "context" in channels:
        cw,ch=dimensions(aspect,720)
        solid_capture(area,region,view,proj,cw,ch,channels["context"])
    if "solid" in channels:
        solid_capture(area,region,view,p,w,h,channels["solid"])
    if {"depth","normal","wire","id","ao"} & channels.keys():
        chunks,palette=geometry(dg,view,info)
        for kind in ("id","wire"):
            if kind not in channels:
                continue
            rgb=draw_pass(chunks,palette,p,w,h,kind)
            write_rgb(channels[kind],rgb)
            if kind=="id":
                info["palette"]={"%02x%02x%02x"%c:n for n,c in palette.items()}
        if {"depth","normal","ao"} & channels.keys():
            data=draw_pass(chunks,palette,p,w,h,"attributes")
            depth=data[:,:,3]
            valid=depth>0
            if not valid.any():
                info["empty_geometry"]=True
            normals=data[:,:,:3]*2-1
            normals/=np.maximum(1e-8,np.linalg.norm(normals,axis=2,keepdims=True))
            if "normal" in channels:
                write_rgb(channels["normal"],np.where(valid[:,:,None],(normals+1)*127.5,0).clip(0,255).astype(np.uint8))
            if "depth" in channels:
                near,far=(float(depth[valid].min()),float(depth[valid].max())) if valid.any() else (0,0)
                info["depth_range_BU"]=[near,far]
                gray=np.where(valid,255-230*(depth-near)/max(1e-7,far-near),0)
                write_rgb(channels["depth"],np.repeat(gray[:,:,None],3,axis=2).clip(0,255).astype(np.uint8))
            if "ao" in channels:
                gray=ssao(depth,normals,p)*255
                write_rgb(channels["ao"],np.repeat(gray[:,:,None],3,axis=2).astype(np.uint8))
    for ch in ("material","render"):
        if ch in channels:
            render_preview(sc,camera,ch,channels[ch],w,h)
    return info

def visibility(opt):
    """Isolated versus in-scene ID masks with identical clipping and pixel grid."""
    sc=bpy.context.scene
    orig=(sc.frame_current,sc.frame_subframe,sc.camera)
    if bpy.context.screen and bpy.context.screen.is_animation_playing:
        raise RuntimeError("Pause playback before a visibility measurement")
    try:
        frame=opt.get("frame")
        if frame is not None:
            sc.frame_set(frame)
            if sc.frame_current!=frame:
                raise ValueError("Frame request failed")
        dg=bpy.context.evaluated_depsgraph_get()
        cam,view,proj,aspect=camera_space(sc,dg,opt)
        targets,members,scope=membership(sc,[opt["target"]],opt.get("group"),opt.get("auto_group",True))
        group_names={o.name for o in targets}
        w,h=dimensions(aspect,opt["size"])
        info=dict(target=opt["target"],camera=cam.name,frame=sc.frame_current_final,scope=scope,
                  coordinates=XY_NOTE,resolution=[w,h],scene=sc.name,
                  method="Visible geometry IDs within camera frame. Filled opaque surfaces only, no alpha or post effects.")
        chunks,palette=geometry(dg,view,info)
        subset=[chunk for chunk in chunks if chunk[-1] in group_names]
        if not subset:
            raise ValueError("The target has no visible filled surface in this view layer")
        def codes(chunks):
            image=draw_pass(chunks,palette,proj,w,h,"id")[:,:,:3].astype(np.uint32)
            return image[:,:,0]*65536+image[:,:,1]*256+image[:,:,2]
        lookup={r*65536+g*256+b:name for name,(r,g,b) in palette.items()}
        isolated=codes(subset)!=0
        area=int(isolated.sum())
        if not area:
            raise ValueError("No in-frame target pixels at this resolution")
        actual=codes(chunks)
        labels=np.zeros((h,w),np.uint8)
        names={"internal":{},"external":{}}
        ids,counts=np.unique(actual[isolated],return_counts=True)
        lut={}
        for code,count in zip(ids,counts):
            name=lookup.get(int(code))
            if not name:
                lut[int(code)]=4
                continue
            tag=1 if name in group_names else (2 if name in members else 3)
            if tag!=1:
                names["internal" if tag==2 else "external"][name]=int(count)
            lut[int(code)]=tag
        classes=np.array([lut[int(code)] for code in ids],dtype=np.uint8)
        labels[isolated]=classes[np.searchsorted(ids,actual[isolated])]
        visible,internal,external,unknown=[int((labels==x).sum()) for x in range(1,5)]
        ys,xs=np.where(isolated)
        x0,x1,y0,y1=int(xs.min()),int(xs.max()+1),int(ys.min()),int(ys.max()+1)
        pad=max(6,int(.12*max(x1-x0,y1-y0)))
        rect=[max(0,x0-pad),max(0,y0-pad),min(w,x1+pad),min(h,y1+pad)]
        l,t,r,b=rect
        region=labels[t:b,l:r]
        colors=np.array([[21,29,43],[55,206,178],[255,185,65],[240,80,87],[161,108,226]],np.uint8)
        for path,grid in zip(opt["paths"],[region>0,region==1,region]):
            write_rgb(path,colors[grid.astype(np.uint8)])
        info.update(isolated_pixels=area,visible_pixels=visible,internal_pixels=internal,
                    external_pixels=external,unclassified_pixels=unknown,
                    visible_fraction=round(visible/area,6),blockers=names,
                    crop=[l/w,t/h,r/w,b/h],tile=[r-l,b-t])
        return info
    finally:
        if opt.get("frame") is not None:
            try:
                sc.frame_set(orig[0],subframe=orig[1])
            finally:
                if sc.camera!=orig[2]:
                    sc.camera=orig[2]
