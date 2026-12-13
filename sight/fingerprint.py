# SPDX-License-Identifier: GPL-3.0-or-later
"""Hash evaluated geometry, material graphs and view settings. No changes to the scene."""
import bpy
import hashlib
import numpy as np
import os


def digest(value):
    return hashlib.blake2b(repr(value).encode(), digest_size=16).hexdigest()


def socket_value(s):
    v = getattr(s, "default_value", None)
    if isinstance(v, bpy.types.ID):
        return v.name_full
    if isinstance(v, str):
        return v
    try:
        return tuple(v)
    except TypeError:
        return v


def graph(tree):
    if not tree:
        return None
    if tree in seen:
        return seen[tree]
    seen[tree] = tree.name_full
    nodes = []
    for n in tree.nodes:
        data = [n.name, n.bl_idname, n.mute, [socket_value(s) for s in n.inputs],
                [socket_value(s) for s in n.outputs if not n.inputs or n.type in {"RGB","VALUE"}]]
        for attr in ("operation", "blend_type", "distribution", "interpolation", "projection",
                     "space", "attribute_name", "extension", "uv_map", "noise_dimensions"):
            data.append(getattr(n, attr, None))
        if getattr(n, "image", None):
            data.append((n.image.name_full, n.image.filepath, n.image.colorspace_settings.name))
        if getattr(n, "color_ramp", None):
            data.append((n.color_ramp.interpolation, [(e.position, tuple(e.color)) for e in n.color_ramp.elements]))
        data.append(graph(getattr(n, "node_tree", None)))
        nodes.append(data)
    links = [(a.from_node.name, a.from_socket.identifier, a.to_node.name, a.to_socket.identifier)
             for a in tree.links]
    seen[tree] = digest((nodes,links))
    return seen[tree]


def geometry(mesh):
    if mesh in geo_cache:
        return geo_cache[mesh]
    h = hashlib.blake2b(digest((len(mesh.vertices),len(mesh.edges),len(mesh.polygons))).encode(),digest_size=16)
    def add(seq, key, dimension, dtype):
        if len(seq):
            buf = np.empty(len(seq)*dimension, dtype=dtype)
            seq.foreach_get(key, buf)
            h.update(buf)
    add(mesh.vertices, "co", 3, np.float32)
    add(mesh.edges, "vertices", 2, np.int32)
    add(mesh.loops, "vertex_index", 1, np.int32)
    add(mesh.polygons, "loop_start", 1, np.int32)
    add(mesh.polygons, "material_index", 1, np.int32)
    add(mesh.polygons, "use_smooth", 1, np.bool_)
    if mesh.uv_layers.active:
        add(mesh.uv_layers.active.data, "uv", 2, np.float32)
    geo_cache[mesh] = h.hexdigest()
    return geo_cache[mesh]


sc = bpy.context.scene
dg = bpy.context.evaluated_depsgraph_get()
geo_cache, seen, objects = {}, {}, {}
for original in sc.objects:
    o = original.evaluated_get(dg)
    attrs = [getattr(o.data,k,None) for k in ("lens","energy","ortho_scale","shift_x","shift_y","size","clip_end","clip_start")]
    if hasattr(o.data,"color"):
        attrs.append(tuple(o.data.color))
    mats = [(s.material.name_full, tuple(s.material.diffuse_color), graph(s.material.node_tree))
            if s.material else None for s in o.material_slots]
    mesh = geometry(o.data) if o.type == "MESH" else None
    objects[original.name] = digest((tuple(map(tuple,o.matrix_world)),tuple(o.dimensions),
                                     original.visible_get(),o.hide_render,attrs,mats,mesh,tuple(o.color)))
vp = []
if _BS_P.get("view") == "viewport":
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                vp.append((tuple(map(tuple,space.region_3d.perspective_matrix)),space.shading.type,
                           space.overlay.show_overlays))
world = (tuple(sc.world.color),graph(sc.world.node_tree)) if sc.world else None
scene_hash = digest((sc.frame_current_final,sc.camera.name if sc.camera else None,
                     sc.render.resolution_x,sc.render.resolution_y,sc.view_settings.exposure,world,vp,objects))
result = dict(pid=os.getpid(),file=bpy.data.filepath,scene=sc.name,frame=sc.frame_current,
              digest=scene_hash,objects=objects)
