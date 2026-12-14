# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import importlib.util
import json
import os
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP, Image
from mcp.types import ToolAnnotations
from pydantic import Field

import inspect
import typing
from pydantic import TypeAdapter
from contextvars import ContextVar
if __package__:
    from .capture_runtime import analysis_code, ROOT, STATUS_CODE, capture_code
else:
    from capture_runtime import analysis_code, ROOT, STATUS_CODE, capture_code

route = ContextVar("sight_route", default=None)
live_route = None

def configure_transport(transport, cache_callback=None):
    global live_route, record_cache
    record_cache=cache_callback
    live_route = transport


COMPOSE_SCRIPT = Path(__file__).with_name("compose_sheet.py")
REQUEST_LOCK = threading.Lock()
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

compact = os.getenv("SIGHT_COMPACT") == "1"
common = (
    "Sight 2.3.1. Verify the active file and camera with blender_visual_status. "
    "Start live inspection with blender_observe. Use blender_audit for geometry, "
    "blender_visibility for visible area and blender_check for animation. "
    "Material/render passes replace Render Result. Never saves the blend. "
)
if compact:
    guidance = (
        "Compact mode. For camera detail call blender_observe(view='camera', focus='Cube'). "
        "For other live views use blender_observe(method='inspect_object', "
        "options={'object_name':'Cube'}). Pass all method arguments inside options. "
        "For passes or picking use method='passes' or method='pick'. "
        "These methods are not standalone live tools. "
    )
else:
    guidance = (
        "Use blender_detail for a close-up, blender_passes and blender_pick for visible "
        "surfaces, and blender_camera_contact_sheet to compare frames. "
    )
checkpoint_guidance = (
    "For Write checkpoints use blender_branch(session, revision, tool, arguments) "
    "with the original full tool name, including tools hidden from the live list."
) if __package__ else ""

server = FastMCP("codex_blender_inspect", instructions=common + guidance + checkpoint_guidance)
record_cache = None
methods = {}


def optional_tool(**kwargs):
    def register(fn):
        methods[fn.__name__] = fn
        if not compact:
            server.tool(**kwargs)(fn)
        return fn
    return register


def invoke(fn, arguments):
    bound = inspect.signature(fn).bind(**(arguments or {}))
    hints = typing.get_type_hints(fn, include_extras=True)
    kwargs = {k: TypeAdapter(hints[k]).validate_python(v) for k,v in bound.arguments.items()}
    return fn(**kwargs)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def request_blender(code: str, operation: str | None = None, settings: dict | None = None) -> dict:
    transport = route.get() or live_route
    if transport is not None:
        result = transport("sight", operation, settings)
        if operation == "status":
            result["transport"] = "branch" if route.get() else "live"
        return result
    try:
        locator = read_json(ROOT / "blender_active_connection.json")
    except FileNotFoundError:
        raise RuntimeError("Blender is not connected. Open the intended file in Blender and run connect_blender.py.")
    bridge = Path(locator["bridge_dir"]).resolve(strict=True)
    if bridge.parent != ROOT or not bridge.name.startswith("blender_connection_"):
        raise RuntimeError("Active Blender bridge is not a connection directory in this workspace.")
    marker = read_json(bridge / "connected.json")
    if marker["pid"] != locator["pid"]:
        raise RuntimeError("Active connection marker does not match the recorded Blender process.")

    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        system = ctypes.WinDLL("kernel32",use_last_error=True)
        system.OpenProcess.restype = wintypes.HANDLE
        system.CloseHandle.argtypes = [wintypes.HANDLE]
        handle=system.OpenProcess(0x1000,False,int(marker["pid"]))
        if handle:
            system.CloseHandle(handle)
        elif ctypes.get_last_error()==87:
            raise RuntimeError("The recorded Blender process has exited. Reconnect Blender.")
    inbox = bridge / "request.json"
    response_path = bridge / "response.json"
    request_id = str(uuid.uuid4())
    pending = bridge / f"visual-{request_id}.pending"
    if marker.get("protocol") in ("codex-inspect-v1","codex-inspect-v2") and (operation not in {"status","capture"} or (settings or {}).get("view") in ("passes","visibility")):
        raise RuntimeError("Older inspection bridge detected. Run the v2.1 share/connect_blender.py in this Blender session.")
    if marker.get("protocol") in ("codex-inspect-v1","codex-inspect-v2","codex-inspect-v2.1"):
        if operation is None:
            raise RuntimeError("The bundled bridge only accepts named inspection operations.")
        request = {"operation": operation, "settings": settings}
    else:
        request = {"code": code}
    payload = json.dumps({"id": request_id, **request})
    with REQUEST_LOCK:
        if inbox.exists() or (bridge / "request.pending.json").exists():
            raise RuntimeError("Blender is waiting on another request; do not replace it.")
        pending.write_text(payload, encoding="utf-8")
        try:
            if os.name == "nt":
                pending.rename(inbox)  # Windows refuses replacement of an existing request
            else:
                os.link(pending, inbox)
        finally:
            pending.unlink(missing_ok=True)

        deadline = time.monotonic() + 48
        while time.monotonic() < deadline:
            try:
                response = read_json(response_path)
            except (FileNotFoundError, PermissionError):
                response = {}
            if response.get("id") == request_id:
                if not response["ok"]:
                    raise RuntimeError(response["error"])
                return response["result"]
            time.sleep(0.08)
    raise RuntimeError(f"Blender did not answer request {request_id}; check the live bridge before retrying.")


@server.tool(annotations=READ_ONLY)
def blender_visual_status() -> dict:
    """Verify a round trip to live Blender and report its active file, scene, frame range, and camera."""
    return dict(request_blender(STATUS_CODE, operation="status"),sight_version="2.3.1")


def request_capture(settings: dict) -> dict:
    return request_blender(capture_code(settings), operation="capture", settings=settings)


def image_response(output: Path, result: dict, max_size: int):
    data = output.read_bytes()
    if data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise RuntimeError("Blender did not produce a valid PNG header.")
    width, height = struct.unpack(">II", data[16:24])
    if (width, height) != (result["width"], result["height"]):
        raise RuntimeError("Blender returned dimensions that do not match the PNG.")
    if not 0 < min(width, height) <= max(width, height) <= max_size:
        raise RuntimeError("The PNG dimensions are outside the requested bounds.")
    result["path"] = str(output)
    return [json.dumps(result, ensure_ascii=False), Image(data=data, format="png")]


@optional_tool(annotations=READ_ONLY, structured_output=False)
def blender_capture_view(
    view: Literal["viewport", "camera"] = "viewport",
    max_size: Annotated[int, Field(ge=256, le=1600)] = 1024,
):
    """Return a real inline PNG at the current frame. Camera uses viewport shading, not final rendering."""
    output = ROOT / "renders" / "codex-visual" / f"{view}-{uuid.uuid4().hex[:12]}.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    result = request_capture({"view": view, "max_size": max_size, "path": str(output)})
    return image_response(output, result, max_size)


def capture_sheet(kind: str, tile_count: int, columns: int, **settings):
    directory = ROOT / "renders" / "codex-visual" / f"{kind}-{uuid.uuid4().hex[:12]}"
    directory.mkdir(parents=True)
    result = request_capture(dict(
        settings, view=kind, paths=[str(directory / f"tile-{index + 1:02}.png") for index in range(tile_count)],
    ))
    output = directory / "sheet.png"
    compose_args = dict(output=str(output), tiles=result["tiles"], columns=columns)
    python = sys.executable if importlib.util.find_spec("PIL") else sys._base_executable
    composed = subprocess.run(
        [python, "-B", str(COMPOSE_SCRIPT)],
        input=json.dumps(compose_args), encoding="utf-8", capture_output=True, timeout=10,
    )
    if composed.returncode:
        raise RuntimeError(f"Could not compose contact sheet: {composed.stderr.strip()}")
    result.update(json.loads(composed.stdout))
    response = image_response(output, result, 2800)
    if record_cache:
        record_cache(directory)
    return response


@optional_tool(annotations=READ_ONLY, structured_output=False)
def blender_camera_contact_sheet(
    frames: Annotated[list[Annotated[int, Field(ge=-1048574, le=1048574)]], Field(min_length=1, max_length=12)] | None = None,
    tile_size: Annotated[int, Field(ge=256, le=640)] = 448,
):
    """Show up to twelve frames in one labeled image, following camera markers and restoring the timeline.

    Omit frames to sample four positions across the scene range. Uses fast solid viewport shading.
    """
    if frames is not None:
        frames = list(dict.fromkeys(frames))
    return capture_sheet("camera_frames", len(frames) if frames is not None else 4, 3,
                         frames=frames, tile_size=tile_size)


@optional_tool(annotations=READ_ONLY, structured_output=False)
def blender_inspect_object(
    object_name: Annotated[str, Field(min_length=1, max_length=256)],
    include_children: bool = False,
    wireframe: bool = False,
    tile_size: Annotated[int, Field(ge=256, le=640)] = 448,
):
    """Inspect one exact Blender object name with isolated front, right and three-quarter views.

    Reports evaluated mesh counts and world-space bounds. Include children for a parent/rig.
    Wireframe overlays actual mesh edges; the scene and viewport are not edited.
    """
    return capture_sheet("object", 3, 3, object_name=object_name, include_children=include_children,
                         wireframe=wireframe, tile_size=tile_size)


@optional_tool(annotations=READ_ONLY, structured_output=False)
def blender_custom_view(eye: tuple[float,float,float], target: tuple[float,float,float],
                        lens: Annotated[float,Field(ge=1,le=1000)] = 50,
                        max_size: Annotated[int,Field(ge=256,le=1600)] = 1024):
    """Preview from world eye toward target. 36 mm horizontal sensor, no scene camera edits."""
    output = ROOT / "renders" / "codex-visual" / f"custom-{uuid.uuid4().hex[:12]}.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    result = request_capture(dict(view="custom",eye=list(eye),target=list(target),lens=lens,
                                  max_size=max_size,path=str(output)))
    return image_response(output,result,max_size)


def analyze(operation, settings):
    params = json.loads(json.dumps(settings, allow_nan=False))
    if len(json.dumps(params)) > 31000:
        raise ValueError("Split the request into smaller batches")
    return request_blender(analysis_code(operation,params),operation,params)


@server.tool(annotations=READ_ONLY)
def blender_check(subject: list[str], camera: str | None = None,
                  frames: list[int] | None = None, start: int | None = None, end: int | None = None,
                  step: Annotated[int,Field(ge=1)] = 1, expect: list[dict] | None = None,
                  obstacles: list[str] | None = None, max_deg_per_frame: float = 3.0,
                  bounds_warnings: bool = False, group: list[str] | None=None,
                  critical: list[str] | None=None, auto_group: bool=True,
                  trace: bool | None=None, origin: Literal["bottom_left","top_left"]="bottom_left") -> dict:
    """Follow camera markers unless camera is explicit. Check framing, occlusion, surface crossings and roll.
    Subject names are objects or collections. expect=[{"frame":24,"x":0.33,"tol":0.05}].
    Nearest Empty or explicit group defines internal hits. critical lists feature objects.
    Probe xy starts top left. origin controls cy and expected y, bottom left for compatibility.
    Use trace for per-sample locations. Obstacles filter mesh proximity/bounds only.
    """
    settings = {k:v for k,v in locals().items() if v is not None}
    if not subject or frames == [] or (frames is not None and (start is not None or end is not None)):
        raise ValueError("Provide subject and either nonempty frames or a range")
    result=analyze("check",settings)
    if len(json.dumps(result,ensure_ascii=False))>18000:
        result["full_report"]=report_file("check",result)
        for observation in result.get("observations",[]):
            for hits in [observation["probes"],*observation["critical"].values()]:
                hits.pop("points",None)
        if len(result.get("observations",[]))>24:
            result["observations"]=result["observations"][:24]
            result["observations_truncated"]=True
    return result


def report_file(label,result):
    path=ROOT/"renders"/"codex-visual"/f"{label}-{uuid.uuid4().hex[:16]}.json"
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf8") as out:
        json.dump(result,out,ensure_ascii=False,indent=1)
    return str(path)


_last_seen = {}


@server.tool(annotations=READ_ONLY, structured_output=False)
def blender_observe(view: Literal["camera","viewport"] | None=None,
                    see: Literal["auto","always","never"]="auto", focus: str | None=None, method: str | None=None, options: dict | None=None):
    """Auto attaches an image at first observation or change. Give the same focus mesh before and after edits to compare a fixed camera detail.
    Optional method: capture_view, detail, passes, pick, inspect_object, custom_view or camera_contact_sheet.
    Pass original tool arguments in options. Leave method unset for automatic observation.
    Force always for texture file contents or unsupported shader parameters. see=never records a baseline without an image.
    """
    if method is not None:
        if focus is not None or view is not None or see!="auto":
            raise ValueError("With method, put all parameters in options")
        fn=methods.get("blender_"+method)
        if not fn:raise ValueError("Unknown observation method")
        result=invoke(fn,options)
        return result if isinstance(result,list) else [json.dumps(result,ensure_ascii=False)]
    if options is not None:raise ValueError("options requires method")
    view = view or ("camera" if focus else "viewport")
    if focus and view!="camera":
        raise ValueError("focus requires view=camera")
    state = analyze("fingerprint",{"view":view})
    key = (state["pid"],state["file"],state["scene"],view,focus)
    objects=state.pop("objects")
    old,previous,prior=_last_seen.get(key,(None,{},None))
    changed=old != state["digest"]
    names=sorted(name for name,v in objects.items() if previous.get(name)!=v) if old else []
    state["baseline"]=old is None
    state["changed_objects"]=names[:32]
    state["changed_count"]=len(names)
    state["removed_objects"]=sorted(previous.keys()-objects.keys())[:32]
    state["changed"] = changed
    response = [json.dumps(state,ensure_ascii=False)]
    if see == "always" or (see == "auto" and changed):
        if focus:
            if prior in _snapshots:
                try:
                    detail=blender_detail(baseline=prior)
                except ValueError as error:
                    if not str(error).startswith("Camera, scene or framing changed"):
                        raise
                    detail=blender_detail(object_name=focus)
            else:
                detail=blender_detail(object_name=focus)
            prior=json.loads(detail[0])["snapshot"]
            response.extend(detail)
        else:
            response.extend(blender_capture_view(view=view))
    if see=="never" and changed:
        prior=None
    _last_seen[key]=(state["digest"],objects,prior)
    if len(_last_seen)>16:
        _last_seen.pop(next(iter(_last_seen)))
    return response






@server.tool(annotations=READ_ONLY)
def blender_audit(objects: list[str] | None = None, profile: Literal["model","asset","blockout"]="model",
                  tolerance: Annotated[float,Field(gt=0,le=.1)]=.00001,
                  triangle_limit: Annotated[int,Field(gt=0)]=150000,
                  physical: bool=False, ground_z: float | None=None,
                  deep: bool=False, include_hidden: bool=False, offset: Annotated[int,Field(ge=0)]=0,
                  batch_size: Annotated[int,Field(ge=1,le=128)]=64,
                  contact_with: list[str] | None=None,
                  expected_contacts: list[tuple[str,str]] | None=None) -> dict:
    """Audit meshes, controllers and collections in pages. Read coverage first. Retry limits with deep.
    Non-meshes: surface and mirror checks. contact_with restricts physical mesh tests,
    expected_contacts records confirmed pairs without warnings. Asset highlights open edges.
    Blockout omits UV and no-material checks. physical adds surface crossings and optional ground_z.
    Review flags can be intentional. Check skipped items. Use example camera_xy_top_left for detail.
    """
    if objects==[]:
        raise ValueError("Give object names or omit objects.")
    result=analyze("audit",locals())
    if len(json.dumps(result,ensure_ascii=False))>22000:
        result["full_report"]=report_file("audit",result)
        result["objects"]=sorted(result["objects"],key=lambda r:(
            not bool(r["skipped"]),not any(i["level"]=="warning" for i in r["issues"]),-len(r["issues"])))[:4]
        result["objects_truncated"]=True
    return result


_snapshots = {}
Box = tuple[float,float,float,float]
Channel = Literal["solid","wire","normal","id","depth","ao","material","render"]


def review_post(**options):
    python = sys.executable if importlib.util.find_spec("PIL") else sys._base_executable
    post = subprocess.run([python,"-B",str(Path(__file__).with_name("review_sheet.py"))],
                          input=json.dumps(options),encoding="utf8",capture_output=True,timeout=20)
    if post.returncode:
        raise RuntimeError("Could not compose preview: "+post.stderr[-1200:])
    return json.loads(post.stdout)


def cached(token,kind):
    rec=_snapshots.get(token)
    if not rec or kind not in rec["files"]:
        raise ValueError("Use a matching snapshot from this session (last 32).")
    return rec


def inspect_passes(channels,size,camera=None,object_name=None,box=None,baseline=None,threshold=10):
    prior=None
    if baseline:
        prior=cached(baseline,"context")
        box=prior["box"]
        camera=prior["camera"]
        size=prior["size"]
    if box is not None:
        l,t,r,b=box
        if not(0<=l<r<=1 and 0<=t<b<=1 and min(r-l,b-t)>=.0001):
            raise ValueError("Expected normalized left, top, right, bottom")
    token=uuid.uuid4().hex[:16]
    directory=ROOT/"renders"/"codex-visual"/("review-"+token)
    directory.mkdir(parents=True)
    files={c:str(directory/(c+".png")) for c in channels}
    options=dict(view="passes",channels=channels,size=size,camera=camera,object_name=object_name,
                 box=list(box) if box else None,paths=list(files.values()))
    meta=request_capture(json.loads(json.dumps(options,allow_nan=False)))
    identity=[meta[k] for k in ("pid","scene","file","camera","projection","width","height")]
    if prior and identity!=prior["identity"]:
        raise ValueError("Camera, scene or framing changed. Establish a new baseline.")
    palette=meta.pop("palette",{})
    if palette:
        legend=directory/"object_ids.json"
        legend.write_text(json.dumps(palette,ensure_ascii=False,indent=2),encoding="utf-8")
        meta["id_legend"]=str(legend)
    out=directory/"sheet.png"
    tile=[meta.pop("width"),meta.pop("height")]
    details=review_post(files=files,output=str(out),size=tile,box=meta["box"],threshold=threshold,
                        previous=prior["files"]["solid"] if prior else None)
    _snapshots[token]=dict(identity=identity,files=files,box=meta["box"],size=size,camera=meta["camera"],palette=palette)
    while len(_snapshots)>32:
        _snapshots.pop(next(iter(_snapshots)),None)
    meta.update(snapshot=token,files=files,original_size=tile,**details)
    if prior:
        meta["delta"]=str(directory/"delta.png")
    if record_cache:record_cache(directory)
    return image_response(out,meta,3250)


@optional_tool(annotations=READ_ONLY,structured_output=False)
def blender_detail(object_name: str | None=None, box: Box | None=None, camera: str | None=None,
                   baseline: str | None=None, size: Annotated[int,Field(ge=256,le=2048)]=1280,
                   threshold: Annotated[int,Field(ge=0,le=255)]=10):
    """High-resolution solid detail and overview. Specify one of object_name, normalized box
    [left,top,right,bottom] from top left, or a previous detail snapshot as baseline.
    Baseline reuses the exact crop. Orange highlights changes above threshold on a 0–255 scale.
    """
    if sum(v is not None for v in (object_name,box,baseline))!=1 or object_name=="" or baseline=="":
        raise ValueError("Specify exactly one of object_name, box or baseline")
    return inspect_passes(["context","solid"],size,camera,object_name,box,baseline,threshold)


@optional_tool(annotations=READ_ONLY,structured_output=False)
def blender_passes(channels: list[Channel] | None=None, camera: str | None=None,
                   box: Box | None=None, size: Annotated[int,Field(ge=256,le=2048)]=720):
    """Matched camera passes for visible filled meshes. ID maps to names using blender_pick.
    Default solid, depth, camera normals, id, actual edges and screen-space AO (<=1280).
    Explicit material/render channels use temporary Cycles scenes (<=960, full frame only),
    consume CPU and replace Blender Render Result. Material adds neutral world fill.
    """
    if channels is None:
        channels=["solid","depth","normal","id","wire","ao"]
    channels=list(dict.fromkeys(channels))
    if not channels or set(channels)-{"solid","depth","normal","id","wire","ao","material","render"}:
        raise ValueError("Select a supported channel")
    if set(channels)&{"render","material"} and (size>960 or box is not None):
        raise ValueError("Use full frame and at most 960 px for Cycles")
    if "ao" in channels and size>1280:
        raise ValueError("Use up to 1280 px for AO")
    return inspect_passes(channels,size,camera,box=box)


@optional_tool(annotations=READ_ONLY)
def blender_pick(snapshot: str, x: Annotated[float,Field(ge=0,le=1)],
                 y: Annotated[float,Field(ge=0,le=1)]) -> dict:
    """Look up an ID image at normalized top-left coordinates within a pass tile, excluding captions."""
    snap=cached(snapshot,"id")
    picked=review_post(id_path=snap["files"]["id"],pick=[x,y])
    l,t,r,b=snap["box"]
    return dict(**picked,object=snap["palette"].get(picked["rgb"]),camera_xy=[l+x*(r-l),t+y*(b-t)],
                camera=snap["camera"],snapshot=snapshot)


@server.tool(annotations=READ_ONLY,structured_output=False)
def blender_visibility(target: str, group: list[str] | None=None,
                       auto_group: bool=True, camera: str | None=None,
                       frame: Annotated[int,Field(ge=-1048574,le=1048574)] | None=None,
                       size: Annotated[int,Field(ge=256,le=2048)]=1536):
    """Measure a named object's in-frame visible pixel area. Compares isolated and full-scene ID masks.
    A target may be a controller or collection. The nearest parent Empty defines internal occlusion,
    unless group is explicit or auto_group=false. Opaque geometric coverage, not material opacity.
    """
    directory=ROOT/"renders"/"codex-visual"/("visibility-"+uuid.uuid4().hex[:16])
    directory.mkdir(parents=True)
    files={k:str(directory/(k+".png")) for k in ("isolated","visible","comparison")}
    info=request_capture(dict(view="visibility",target=target,group=group,auto_group=auto_group,
                              camera=camera,frame=frame,size=size,paths=list(files.values())))
    output=directory/"sheet.png"
    info.update(review_post(files=files,output=str(output),size=info["tile"]))
    info["files"]=files
    if record_cache:record_cache(directory)
    return image_response(output,info,3100)


if __name__=="__main__":
    server.run()
