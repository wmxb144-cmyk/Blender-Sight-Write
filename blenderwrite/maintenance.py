# SPDX-License-Identifier: GPL-3.0-or-later
"""Clean managed render files and prune explicitly temporary working histories."""
import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path
from transport import PROJECT, STORE

CACHE=PROJECT/"renders"/"codex-visual"
DAY=86400
MARKER=".sight-cache.json"


def regular(path):
    return not (getattr(path.lstat(),"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT) and not path.is_symlink()


def generated(folder):
    return (folder.parent==CACHE and re.fullmatch(r"(?:(?:gate|review|visibility)-[a-f0-9]{16}|(?:camera_frames|object)-[a-f0-9]{12})",folder.name)
            and regular(folder) and folder.resolve().parent==CACHE.resolve())


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def record(folder):
    """Only mark complete output sets created by this version."""
    if not generated(folder):return
    files={p.name:fingerprint(p) for p in folder.iterdir()
           if regular(p) and p.is_file() and p.suffix in {".png",".json"} and p.name!=MARKER}
    with (folder/MARKER).open("x",encoding="utf8") as out:
        json.dump(files,out)


def sweep(cache=CACHE,store=STORE,*,apply=False,days=14,now=None):
    now=time.time() if now is None else now
    report={"cache_files":0,"bytes":0,"temporary":[],"stale":[],"skipped":0}
    if days>0 and cache==CACHE and cache.is_dir() and regular(cache) and regular(cache.parent):
        for marker in cache.glob("*/"+MARKER):
            folder=marker.parent
            try:
                if not generated(folder) or not regular(marker) or marker.stat().st_mtime>now-days*DAY:continue
                hashes=json.loads(marker.read_bytes())
                if not isinstance(hashes,dict) or not hashes:continue
                paths=list(folder.iterdir())
                if {p.name for p in paths}!=set(hashes)|{MARKER}:continue
                files=[p for p in paths if p!=marker]
                if any(not regular(p) or not p.is_file() or p.suffix not in {".png",".json"}
                       or p.stat().st_mtime>now-days*DAY or fingerprint(p)!=hashes[p.name] for p in files):continue
                report["cache_files"]+=len(files)
                report["bytes"]+=sum(p.stat().st_size for p in files)
                if apply:
                    for p in files:p.unlink()
                    marker.unlink()
                    folder.rmdir()
            except (ValueError,OSError,TypeError):
                report["skipped"]+=1
    sessions=store/"sessions"
    if not sessions.exists() or not regular(sessions) or not regular(store):return report
    for path in sessions.glob("*/history.json"):
        try:
            sid=path.parent.name
            if not re.fullmatch("[a-f0-9]{16}",sid) or not regular(path.parent) or not regular(path):continue
            age=(now-path.stat().st_mtime)/DAY
            meta=json.loads(path.read_bytes())
            if meta["session"]!=sid:continue
            ttl=meta.get("temporary_days")
            if age>=30:report["stale"].append(sid)
            if type(ttl)!=int or not 1<=ttl<=365 or age<ttl or store!=STORE:continue
            from extras import bw_prune
            plan=bw_prune(sid,meta["revision"],keep_last=1)
            if not plan["remove"]:continue
            report["temporary"].append({"session":sid,"bytes":plan["reclaim"]})
            if apply:
                bw_prune(sid,meta["revision"],keep_last=1,confirm=plan["confirm"])
        except (ValueError,KeyError,OSError,TypeError,RuntimeError):
            report["skipped"]+=1
    return report


def run(apply=False):
    return sweep(apply=apply,days=int(os.getenv("BW_CACHE_DAYS","14")))


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    print(json.dumps(run(parser.parse_args().apply),indent=2))
