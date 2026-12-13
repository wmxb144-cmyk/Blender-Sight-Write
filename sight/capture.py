# SPDX-License-Identifier: GPL-3.0-or-later
import bpy


def find_viewport():
    active = bpy.context.window
    windows = list(bpy.context.window_manager.windows)
    windows.sort(key=lambda window: window != active)
    for window in windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                region = next((item for item in area.regions if item.type == "WINDOW"), None)
                if region and min(region.width, region.height) > 1:
                    return window, area, region
    raise RuntimeError("No visible 3D Viewport found in the connected Blender window.")


def save_offscreen(buffer, output, width, height):
    import numpy as np

    pixels = buffer.texture_color.read()
    pixels.dimensions = width * height * 4
    rgba = np.asarray(pixels, dtype=np.float32) / 255.0
    image = bpy.data.images.new("Codex preview", width, height, alpha=True)
    try:
        image.pixels.foreach_set(rgba)
        image.filepath_raw = output
        image.file_format = "PNG"
        image.save()
    finally:
        bpy.data.images.remove(image)


def viewport_preview(area, region, output, max_size):
    """Draw the current region with its own view and projection, including quad view."""
    import gpu

    context = bpy.context
    rv = context.region_data
    if rv is None:
        raise RuntimeError("The selected 3D region has no view matrix.")
    ratio = min(1.0, max_size / max(region.width, region.height))
    width, height = [max(1, round(n * ratio)) for n in (region.width, region.height)]
    view = rv.view_matrix.copy()
    projection = rv.window_matrix.copy()
    space = area.spaces.active
    target = gpu.types.GPUOffScreen(width, height)
    try:
        target.draw_view3d(context.scene, context.view_layer, space, region,
                           view, projection, do_color_management=True)
        save_offscreen(target, output, width, height)
    finally:
        target.free()
    return dict(width=width, height=height, method="viewport_offscreen",
                perspective=rv.view_perspective, shading=space.shading.type, success=True)


def camera_preview(area, region, output, max_size):
    import gpu

    scene = bpy.context.scene
    if not scene.camera:
        raise RuntimeError("The active scene does not have a camera.")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    camera = scene.camera.evaluated_get(depsgraph)
    if camera.data.type not in {"PERSP", "ORTHO"}:
        raise RuntimeError("Camera preview supports perspective and orthographic cameras only.")

    render = scene.render
    camera_width = render.resolution_x * render.pixel_aspect_x
    camera_height = render.resolution_y * render.pixel_aspect_y
    scale = max_size / max(camera_width, camera_height)
    width, height = max(1, round(camera_width * scale)), max(1, round(camera_height * scale))
    projection = camera.calc_matrix_camera(
        depsgraph, x=render.resolution_x, y=render.resolution_y,
        scale_x=render.pixel_aspect_x, scale_y=render.pixel_aspect_y,
    )
    space = area.spaces.active
    overlays_visible = space.overlay.show_overlays
    buffer = gpu.types.GPUOffScreen(width, height)
    try:
        space.overlay.show_overlays = False
        buffer.draw_view3d(
            scene, bpy.context.view_layer, space, region,
            camera.matrix_world.normalized().inverted(), projection, do_color_management=True,
        )
        save_offscreen(buffer, output, width, height)
    finally:
        space.overlay.show_overlays = overlays_visible
        buffer.free()

    return {"width": width, "height": height, "method": "camera_offscreen", "camera": camera.name}


def camera_frames(area, region, options):
    if bpy.context.screen.is_animation_playing:
        raise RuntimeError("Pause timeline playback before capturing a camera contact sheet.")
    scene = bpy.context.scene
    original_frame = scene.frame_current
    original_subframe = scene.frame_subframe
    original_camera = scene.camera
    shading = area.spaces.active.shading
    original_shading = shading.type
    frames = options["frames"]
    if frames is None:
        start, end = scene.frame_start, scene.frame_end
        frames = sorted({round(start + (end - start) * step / 3) for step in range(4)})
    tiles = []
    try:
        if shading.type != "SOLID":
            shading.type = "SOLID"
        for index, frame in enumerate(frames):
            scene.frame_set(frame)
            if scene.frame_current != frame or scene.frame_subframe:
                raise RuntimeError(f"Failed to set frame {frame}")
            output = options["paths"][index]
            tile = camera_preview(area, region, output, options["tile_size"])
            tiles.append(dict(tile, frame=frame, path=output, label=f"Frame {frame}"))
    finally:
        try:
            scene.frame_set(original_frame, subframe=original_subframe)
        finally:
            if scene.camera != original_camera:
                scene.camera = original_camera
            if shading.type != original_shading:
                shading.type = original_shading
    return {"scene": scene.name, "tiles": tiles}


def capture(options):
    window, area, region = find_viewport()
    with bpy.context.temp_override(window=window, area=area, region=region):
        if options["view"] == "visibility":
            return visibility(options)
        if options["view"] == "passes":
            return passes(area,region,options)
        if options["view"] == "custom":
            return custom_preview(area, region, options)
        if options["view"] == "camera_frames":
            return camera_frames(area, region, options)
        if options["view"] == "object":
            return inspect_object(options)
        if options["view"] == "viewport":
            result = viewport_preview(area, region, options["path"], options["max_size"])
        else:
            result = camera_preview(area, region, options["path"], options["max_size"])
        scene = bpy.context.scene
        result.update(view=options["view"], scene=scene.name, frame=scene.frame_current)
        return result


def custom_preview(area, region, options):
    import gpu, math
    from mathutils import Matrix, Vector
    scene = bpy.context.scene
    eye, target = Vector(options["eye"]), Vector(options["target"])
    lens = float(options["lens"])
    if len(eye)!=3 or len(target)!=3 or not all(map(math.isfinite, (*eye,*target))) or (target-eye).length < 1e-5 or not 1 <= lens <= 1000:
        raise ValueError("Provide distinct 3D points and a valid focal length")
    rotation = (target-eye).to_track_quat("-Z","Y")
    view = (Matrix.Translation(eye) @ rotation.to_matrix().to_4x4()).inverted()
    r = scene.render
    aspect = r.resolution_x*r.pixel_aspect_x/(r.resolution_y*r.pixel_aspect_y)
    size = options["max_size"]
    width, height = max(1,round(size*min(1,aspect))), max(1,round(size*min(1,1/aspect)))
    n, f = .01, max(10000, (target-eye).length*10)
    k = lens / 18
    proj = Matrix(((k,0,0,0),(0,k*aspect,0,0),(0,0,-(f+n)/(f-n),-2*f*n/(f-n)),(0,0,-1,0)))
    space = area.spaces.active
    old = space.overlay.show_overlays
    buf = gpu.types.GPUOffScreen(width,height)
    try:
        space.overlay.show_overlays = False
        buf.draw_view3d(scene,bpy.context.view_layer,space,region,view,proj,do_color_management=True)
        save_offscreen(buf,options["path"],width,height)
    finally:
        space.overlay.show_overlays = old
        buf.free()
    return dict(width=width,height=height,eye=list(eye),target=list(target),lens=lens,frame=scene.frame_current,view="custom")


result = capture(settings)
