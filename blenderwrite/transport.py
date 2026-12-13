# SPDX-License-Identifier: GPL-3.0-or-later
"""One local, user-scoped, project-specific mailbox per Blender process."""
import hashlib, json, os, time, uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent
PROJECT = BASE.parent
SIGHT = PROJECT / "sight"
WRITE = BASE
STORE = (PROJECT.parent if PROJECT.name == "blender-tools-2.2.1" else PROJECT) / "BlenderWrite-data"
key = hashlib.sha256(str(BASE).casefold().encode()).hexdigest()[:20]
HOME = Path(os.environ["LOCALAPPDATA"]) / "BlenderWrite" / key
ACTIVE = HOME / "active.json"


def put(path, obj):
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(obj, allow_nan=False), encoding="utf8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_bytes())


def call(channel, op, params=None, timeout=45, locator=ACTIVE):
    try:
        active = read(locator)
    except FileNotFoundError:
        raise RuntimeError("Run blenderwrite/connect.py in Blender first") from None
    sid = uuid.UUID(active["session"]).hex
    folder = locator.parent / sid
    if time.time() - (folder/"heartbeat").stat().st_mtime > 8:
        raise RuntimeError("No recent heartbeat. Blender is busy or closed. Inspect before retry.")
    rid = f"{time.time_ns():020}-{uuid.uuid4().hex[:16]}"
    task = folder / (rid + ".job")
    reply = folder / (rid + ".reply")
    end = time.monotonic() + timeout
    put(task, dict(session=sid, id=rid, channel=channel, op=op,
                   params=params, expires=time.time()+timeout))
    while time.monotonic() < end:
        try:
            data = read(reply)
        except (FileNotFoundError, PermissionError):
            time.sleep(.035)
            continue
        reply.unlink(missing_ok=True)
        if data["id"] != rid or data["session"] != sid:
            raise RuntimeError("Mismatched Blender response")
        if "error" in data:
            raise RuntimeError(data["error"])
        return data["result"]
    try:
        task.unlink()
    except FileNotFoundError:
        raise TimeoutError(f"{rid} already claimed. Recheck scene, do not replay blindly.")
    raise TimeoutError(f"{rid} cancelled before execution")
