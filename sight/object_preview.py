# SPDX-License-Identifier: GPL-3.0-or-later
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector


def evaluated_meshes(target, include_children):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    objects = [target, *target.children_recursive] if include_children else [target]
    chunks = []
    counts = dict(vertices=0, edges=0, faces=0, triangles=0)
    for obj in objects:
        if obj.type != "MESH":
            continue
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            mesh.calc_loop_triangles()
            sizes = dict(vertices=len(mesh.vertices), edges=len(mesh.edges),
                         faces=len(mesh.polygons), triangles=len(mesh.loop_triangles))
            for key, value in sizes.items():
                counts[key] += value
            if max(counts.values()) > 300_000:
                raise RuntimeError("Object inspection is limited to 300,000 evaluated elements per count.")
            if not sizes["vertices"]:
                continue
            vertices = np.empty((sizes["vertices"], 3), dtype=np.float32)
            triangles = np.empty((sizes["triangles"], 3), dtype=np.int32)
            edges = np.empty((sizes["edges"], 2), dtype=np.int32)
            mesh.vertices.foreach_get("co", vertices.ravel())
            mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
            mesh.edges.foreach_get("vertices", edges.ravel())
            transform = np.asarray(evaluated.matrix_world, dtype=np.float64)
            points = vertices @ transform[:3, :3].T + transform[:3, 3]
            chunks.append((points, triangles, edges))
        finally:
            evaluated.to_mesh_clear()
    if not chunks:
        raise RuntimeError("The target has no evaluated mesh geometry. Try include_children for a parent object.")
    return chunks, counts


def object_batches(chunks, center, wireframe):
    faces = []
    lines = []
    for points, triangles, edges in chunks:
        vertices = (points - center).astype(np.float32)
        faces.append(vertices[triangles])
        if wireframe or not len(triangles):
            lines.append(vertices[edges].reshape(-1, 3))
    face_shader = gpu.shader.from_builtin("SMOOTH_COLOR")
    edge_shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    face_points = np.concatenate(faces)
    face_batch = None
    if len(face_points):
        normals = np.cross(face_points[:, 1] - face_points[:, 0], face_points[:, 2] - face_points[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        direction = np.asarray((0.28, -0.45, 0.85))
        lighting = 0.48 + 0.45 * np.abs(normals @ direction) / np.maximum(lengths, 1e-12)
        color = np.column_stack((lighting * 0.68, lighting * 0.82, lighting, np.ones_like(lighting)))
        color = color.astype(np.float32)
        face_batch = batch_for_shader(face_shader, "TRIS", {
            "pos": face_points.reshape(-1, 3), "color": np.repeat(color, 3, axis=0),
        })
    line_batch = None
    if lines and any(len(line) for line in lines):
        line_batch = batch_for_shader(edge_shader, "LINES", {"pos": np.concatenate(lines)})
    if face_batch is None and line_batch is None:
        raise RuntimeError("The evaluated mesh contains only loose vertices; no faces or edges to preview.")
    return face_batch, face_shader, line_batch, edge_shader


def draw_object_views(options, chunks, center, radius):
    batches = object_batches(chunks, center, options["wireframe"])
    face_batch, face_shader, line_batch, edge_shader = batches
    views = [
        ("Front (-Y)", (0, -1, 0)),
        ("Right (+X)", (1, 0, 0)),
        ("Three-quarter", (1, -1, 0.78)),
    ]
    size = options["tile_size"]
    scale = 1 / (radius * 1.12)
    projection = Matrix.Diagonal((scale, scale, -scale, 1))
    offscreen = gpu.types.GPUOffScreen(size, size)
    depth_test = gpu.state.depth_test_get()
    depth_mask = gpu.state.depth_mask_get()
    blend = gpu.state.blend_get()
    tiles = []
    try:
        for (label, direction), output in zip(views, options["paths"]):
            view = (-Vector(direction)).to_track_quat("-Z", "Y").to_matrix().to_4x4().inverted()
            with offscreen.bind(), gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                framebuffer = gpu.state.active_framebuffer_get()
                framebuffer.clear(color=(0.08, 0.10, 0.14, 1), depth=1)
                gpu.state.blend_set("NONE")
                gpu.state.depth_mask_set(True)
                gpu.state.depth_test_set("LESS_EQUAL")
                gpu.matrix.load_matrix(view)
                gpu.matrix.load_projection_matrix(projection)
                if face_batch:
                    face_batch.draw(face_shader)
                if line_batch:
                    edge_projection = projection.copy()
                    edge_projection[2][3] -= 0.0004
                    gpu.matrix.load_projection_matrix(edge_projection)
                    edge_shader.bind()
                    edge_shader.uniform_float("color", (0.09, 0.14, 0.20, 1))
                    line_batch.draw(edge_shader)
            save_offscreen(offscreen, output, size, size)
            tiles.append(dict(label=label, path=output, width=size, height=size))
    finally:
        gpu.state.depth_test_set(depth_test)
        gpu.state.depth_mask_set(depth_mask)
        gpu.state.blend_set(blend)
        offscreen.free()
    return tiles


def inspect_object(options):
    scene = bpy.context.scene
    name = options["object_name"]
    target = scene.objects.get(name)
    if not target:
        raise RuntimeError(f"No object named {name!r} in the active scene; use its exact Blender name.")
    chunks, counts = evaluated_meshes(target, options["include_children"])
    lower = np.min([points.min(axis=0) for points, _, _ in chunks], axis=0)
    upper = np.max([points.max(axis=0) for points, _, _ in chunks], axis=0)
    center = (lower + upper) / 2
    radius = max(np.linalg.norm(upper - center), 1e-8)
    return {
        "scene": scene.name,
        "frame": scene.frame_current,
        "object": target.name,
        "mesh_objects": len(chunks),
        "includes_children": options["include_children"],
        "wireframe": options["wireframe"],
        "world_dimensions_blender_units": np.round(upper - lower, 6).tolist(),
        "bounds_world": [np.round(lower, 6).tolist(), np.round(upper, 6).tolist()],
        **counts,
        "tiles": draw_object_views(options, chunks, center, radius),
    }
