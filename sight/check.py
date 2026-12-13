# SPDX-License-Identifier: GPL-3.0-or-later
# Blender Sight 1.1.0 adapted for the Codex bridge.
# Parameters are provided by capture_runtime.
# Read-only apart from frame_set; the user's current frame is restored at the end.
import bpy, json, math
from mathutils import Vector
from bpy_extras.object_utils import world_to_camera_view


def _bs_check(P):
    sc = bpy.context.scene

    fixed = sc.objects.get(P["camera"]) if P.get("camera") else None
    cam = fixed if P.get("camera") else sc.camera
    if cam is None or cam.type != 'CAMERA':
        return {"ok": False, "error": "camera not found (give camera=<object name> or set scene.camera): %r" % P.get("camera")}

    subj,members,scope=membership(sc,P["subject"],P.get("group"),P.get("auto_group",True))
    subj_names={o.name for o in subj}
    obstacles=surfaces(sc,P["obstacles"]) if P.get("obstacles") else sc.objects
    obst=[o for o in obstacles if o.type=="MESH" and o.name not in members and o.visible_get()]
    critical=P.get("critical") or []
    if len(critical)>6 or (critical and len(critical)*len(P.get("frames") or [])>100):
        raise ValueError("Split into smaller feature batches")
    origin=P.get("origin","bottom_left")
    if origin not in ("bottom_left","top_left"):
        raise ValueError("Invalid origin")
    min_h = float(P.get("collide_min_height", 0.1))
    max_deg = float(P.get("max_deg_per_frame", 3.0))

    if P.get("frames"):
        frames = sorted({int(f) for f in P["frames"]})
    else:
        a = int(P.get("start", sc.frame_start)); b = int(P.get("end", sc.frame_end)); st = max(1, int(P.get("step", 1)))
        if (b-a)//st >= 2000:
            raise ValueError("Use a larger step")
        frames = list(range(a, b + 1, st))
        if frames:
            frames = sorted(set(frames + [b] + [int(e["frame"]) for e in P.get("expect",[]) if "frame" in e and a <= int(e["frame"]) <= b]))
    if not frames:
        return {"ok": False, "error": "no frames to check"}
    cuts = sorted({m.frame for m in sc.timeline_markers if m.camera and frames[0] < m.frame <= frames[-1]}) if not fixed else []
    if cuts and not P.get("frames"):
        frames = sorted(set(frames).union(cuts, (f-1 for f in cuts)))
    if len(frames) > 2000:
        return {"ok": False, "error": "too many frames (%d); use step" % len(frames)}
    fps = sc.render.fps / (sc.render.fps_base or 1.0)

    if critical and len(critical)*len(frames)>100:
        raise ValueError("At most 100 feature/frame combinations per request")
    detail=P.get("trace",len(frames)<=12)
    if detail and len(frames)>64:
        raise ValueError("Use trace=false, or select at most 64 frames")
    observations=[]
    def wbox(o):
        return scene_box(o.evaluated_get(dg))

    def overlap(a, b, eps=1e-4):
        return all(a[0][i] < b[1][i] - eps and b[0][i] < a[1][i] - eps for i in range(3))

    if bpy.context.screen and bpy.context.screen.is_animation_playing:
        raise RuntimeError("Pause playback before checking")
    prev_frame, sub, active = sc.frame_current, sc.frame_subframe, sc.camera
    rows = []
    prev = None
    try:
        for f in frames:
            sc.frame_set(f)
            if sc.frame_current != f or sc.frame_subframe:
                raise RuntimeError(f"Requested frame {f}, got {sc.frame_current_final}")
            dg = bpy.context.evaluated_depsgraph_get()
            camera = fixed or sc.camera
            if not camera or camera.data.type not in {'PERSP', 'ORTHO'}:
                raise ValueError(f"Missing or unsupported camera at frame {f}")
            cam = camera.evaluated_get(dg)
            rotation = cam.matrix_world.to_quaternion().normalized()
            cpos = cam.matrix_world.translation.copy()
            fwd = (cam.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()

            boxes = [(o,b) for o in subj if o.visible_get() and (b:=wbox(o))]
            if not boxes:
                raise ValueError(f"No visible subject geometry at {f}")
            pts = [p for _, b in boxes for p in b[2]]
            mn = Vector([min(p[i] for p in pts) for i in range(3)])
            mx = Vector([max(p[i] for p in pts) for i in range(3)])
            ctr = (mn + mx) / 2
            uv = [world_to_camera_view(sc, cam, p) for p in pts]
            xs = [u.x for u in uv]; ys = [u.y for u in uv]
            c = world_to_camera_view(sc, cam, ctr)
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            if all(u.z <= 0 for u in uv) or x1 < 0 or x0 > 1 or y1 < 0 or y0 > 1:
                inf = "none"
            elif any(u.z <= 0 for u in uv) or x0 < 0 or x1 > 1 or y0 < 0 or y1 > 1:
                inf = "partial"
            else:
                inf = "full"

            # occlusion probes: centre of every subject part (largest 12) + shrunk corners of the largest part
            # Stable legacy probe layout on mixed assemblies. Curves still contribute to bounds, ID masks and ownership.
            proxy = [(o,b) for o,b in boxes if o.type=="MESH"] or boxes
            pctr=Vector([(min(b[0][i] for _,b in proxy)+max(b[1][i] for _,b in proxy))/2 for i in range(3)])
            parts = sorted(proxy, key=lambda ob: -((ob[1][1][0] - ob[1][0][0]) * (ob[1][1][1] - ob[1][0][1]) * (ob[1][1][2] - ob[1][0][2])))
            probes = [pctr] + [(Vector(b[0]) + Vector(b[1])) / 2 for _, b in parts[:12]]
            bmn, bmx = Vector(parts[0][1][0]), Vector(parts[0][1][1]); bc = (bmn + bmx) / 2
            probes += [bc + (p - bc) * 0.8 for p in parts[0][1][2]]
            probe=record_hits(sc,dg,cam,probes,subj_names,members,detail=detail)
            features=critical_hits(sc,dg,cam,critical,members,detail)
            observations.append(dict(frame=f,camera=cam.name,probe_layout="mesh-first",probes=probe,critical=features))
            blockers=[key for key,count in probe["by"]["external"].items() for _ in range(count)]

            continuous = (prev is not None and prev["camera"] == cam.name
                          and not any(prev["f"] < cut <= f for cut in cuts))
            segment = cpos - prev["cpos"] if continuous else Vector((0, 0, 0))
            inside, hits, crossings = [], [], []
            for o in obst:
                ob = wbox(o)
                if ob is None:
                    continue
                if all(ob[0][i] - 0.15 < cpos[i] < ob[1][i] + 0.15 for i in range(3)):
                    # An enclosing room is not a collision. Check distance to its surface.
                    obj_eval = o.evaluated_get(dg)
                    mat = obj_eval.matrix_world
                    found, point, _, _ = obj_eval.closest_point_on_mesh(mat.inverted_safe() @ cpos)
                    if found and (mat @ point - cpos).length <= 0.15:
                        inside.append(o.name)
                # Segment against evaluated surfaces. Interpolation and moving obstacles are approximations.
                if segment.length > 1e-6 and all(
                    min(cpos[i],prev["cpos"][i]) <= ob[1][i] and
                    max(cpos[i],prev["cpos"][i]) >= ob[0][i] for i in range(3)):
                    obj = o.evaluated_get(dg)
                    inv = obj.matrix_world.inverted_safe()
                    p0 = inv @ prev["cpos"]
                    delta = inv @ cpos - p0
                    if delta.length > 1e-8 and obj.ray_cast(p0, delta.normalized(), distance=delta.length)[0]:
                        crossings.append(o.name)
                if not P.get("bounds_warnings") or ob[1][2] - ob[0][2] < min_h:
                    continue
                for s, sb in boxes:
                    if overlap(sb, ob):
                        hits.append((s.name, o.name))

            row = {"camera": cam.name, "crossings": crossings, "f": f, "cx": c.x, "cy": c.y if origin=="bottom_left" else 1-c.y, "x0": x0, "x1": x1, "y0": y0, "y1": y1,
                   "w": x1 - x0, "h": y1 - y0, "in_frame": inf, "dist": (ctr - cpos).length,
                   "occluded": len(blockers) / len(probes), "blockers": blockers,
                   "cam_inside": inside, "collisions": hits, "cam": list(cpos),
                   "pitch": math.degrees(math.asin(max(-1.0, min(1.0, fwd.z))))}
            if continuous:
                df = f - prev["f"]
                row["deg_per_frame"] = math.degrees(2 * math.acos(min(1, abs(prev["rotation"].dot(rotation))))) / df
                row["subject_mps"] = (ctr - prev["ctr"]).length * fps / df if df else 0.0
                row["camera_mps"] = (cpos - prev["cpos"]).length * fps / df if df else 0.0
            prev = {"f": f, "camera": cam.name, "rotation": rotation, "ctr": ctr, "cpos": cpos}
            rows.append(row)
    finally:
        try:
            sc.frame_set(prev_frame, subframe=sub)
        finally:
            if sc.camera != active:
                sc.camera = active

    def ranges(fs):
        out, start, last = [], None, None
        for f in fs:
            if start is None:
                start = last = f
            elif f-last == 1:
                last = f
            else:
                out.append("%d" % start if start == last else "%d-%d" % (start, last)); start = last = f
        if start is not None:
            out.append("%d" % start if start == last else "%d-%d" % (start, last))
        return ", ".join(out[:40]) + (f" ... ({len(fs)} samples)" if len(out)>40 else "")

    def top(names, n=4):
        cnt = {}
        for x in names:
            cnt[x] = cnt.get(x, 0) + 1
        return [k for k, _ in sorted(cnt.items(), key=lambda kv: -kv[1])[:n]]

    issues = []
    cross = [r for r in rows if r["crossings"]]
    if cross:
        issues.append({"type":"possible_camera_surface_crossing",
                       "intervals":[[rows[i-1]["f"], r["f"], r["crossings"][:5]] for i,r in enumerate(rows) if r["crossings"]][:30],
                       "count":len(cross), "note":"Straight segments tested against end-frame surfaces. Verify with smaller steps."})
    part = [r["f"] for r in rows if r["in_frame"] == "partial"]
    none = [r["f"] for r in rows if r["in_frame"] == "none"]
    if none:
        issues.append({"type": "out_of_frame", "frames": ranges(none), "detail": "subject completely outside the frame"})
    if part:
        issues.append({"type": "cut_by_frame_edge", "frames": ranges(part), "detail": "subject partly outside the frame"})
    occ = [r for r in rows if r["blockers"]]
    if occ:
        issues.append({"type": "occluded", "frames": ranges([r["f"] for r in occ]),
                       "max_fraction": round(max(r["occluded"] for r in occ), 2),
                       "by": top([b for r in occ for b in r["blockers"]])})
    ins = [r for r in rows if r["cam_inside"]]
    if ins:
        issues.append({"type": "camera_surface_within_0.15_BU", "frames": ranges([r["f"] for r in ins]),
                       "objects": top([b for r in ins for b in r["cam_inside"]])})
    col = [r for r in rows if r["collisions"]]
    if col:
        issues.append({"type": "subject_bounds_overlap", "frames": ranges([r["f"] for r in col]),
                       "pairs": [list(p) for p in top([tuple(p) for r in col for p in r["collisions"]], 6)],
                       "note": "bounding-box test; objects thinner than collide_min_height are ignored"})
    fast = [r for r in rows if r.get("deg_per_frame", 0) > max_deg]
    if fast:
        issues.append({"type": "fast_camera_rotation", "frames": ranges([r["f"] for r in fast]),
                       "max_deg_per_frame": round(max(r["deg_per_frame"] for r in fast), 2)})

    expect_res = []
    by_f = {r["f"]: r for r in rows}
    for e in P.get("expect") or []:
        r = by_f.get(int(e.get("frame", frames[-1])))
        if r is None:
            expect_res.append({"frame": e.get("frame"), "ok": False, "detail": "frame not in checked set"}); continue
        tol = float(e.get("tol", 0.03)); ok = True; got = {}
        for k in ("x", "y"):
            if e.get(k) is not None:
                v = r["cx" if k == "x" else "cy"]; got[k] = round(v, 3)
                ok = ok and abs(v - float(e[k])) <= tol
        if e.get("min_width") is not None:
            got["w"] = round(r["w"], 3); ok = ok and r["w"] >= float(e["min_width"])
        expect_res.append({"frame": r["f"], "ok": ok, "got": got, "want": {k: e[k] for k in e if k != "frame"}})
        if not ok:
            issues.append({"type": "expectation_failed", "frames": str(r["f"]), "got": got, "want": e})

    rep = set(int(x) for x in (P.get("report") or []))
    if not rep:
        n = len(frames); rep = {frames[0], frames[n // 4], frames[n // 2], frames[(3 * n) // 4], frames[-1]}
    def rnd(v):
        return [round(x, 2) for x in v] if isinstance(v, list) else round(v, 3)
    rep.update(cuts)
    samples = [{k: rnd(r[k]) for k in ("f", "cx", "cy", "w", "in_frame", "occluded", "dist", "pitch", "cam",
                                         "deg_per_frame", "subject_mps") if k in r and not isinstance(r[k], str)}
               | {"in_frame": r["in_frame"], "camera": r["camera"]} for r in rows if r["f"] in rep]

    def thirds(x):
        return min((("left_third", 1 / 3), ("centre", 0.5), ("right_third", 2 / 3)), key=lambda t: abs(t[1] - x))[0]
    last = rows[-1]
    stats = {
        "frames_checked": len(rows), "range": "%d-%d" % (frames[0], frames[-1]),
        "max_deg_per_frame": round(max([r.get("deg_per_frame", 0) for r in rows]), 2),
        "subject_mps_max": round(max([r.get("subject_mps", 0) for r in rows]), 2),
        "subject_width_min_max": [round(min(r["w"] for r in rows), 3), round(max(r["w"] for r in rows), 3)],
        "last_frame": {"f": last["f"], "cx": round(last["cx"], 3), "cy": round(last["cy"], 3), "nearest": thirds(last["cx"])},
    }
    return {"ok": True, "coordinates":{"xy":XY_NOTE,"cy_and_expected_y":origin},
            "scope":scope,"observations":observations,
            "probe_note":"occluded = external hits / sampled box points, not pixel area. Critical points are sampled on evaluated vertices.",
            "camera": rows[0]["camera"] if not cuts else "timeline", "cut_frames": cuts, "subject_parts": len(subj), "obstacles": len(obst),
            "probes_per_frame": len(probes), "issues": issues, "expect": expect_res, "stats": stats,
            "samples": samples, "frame_restored_to": prev_frame}


result = _bs_check(_BS_P)
if not result["ok"]:
    raise ValueError(result["error"])
