# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise retention using disposable data only."""
from pathlib import Path
import json, tempfile, hashlib, time, os, sys, shutil, subprocess

def check():
    import maintenance as m
    cache=m.CACHE
    cache.mkdir(parents=True)
    now=time.time()
    for i in range(4):
        folder=cache/("gate-"+f"{i:016x}")
        folder.mkdir()
        png=folder/"a.png"
        png.write_bytes(b"fixture")
        if i!=1:m.record(folder)
        if i==2:png.write_bytes(b"edited")
        if i==3:(folder/"user.txt").touch()
    for kind in ("object","camera_frames"):
        for length in (12,16):
            folder=cache/(kind+"-"+"a"*length)
            folder.mkdir()
            (folder/"sheet.png").write_bytes(b"sheet")
            (folder/"tile-1.png").write_bytes(b"tile")
            m.record(folder)
            assert (folder/m.MARKER).exists()==(length==12)
    for i in range(2):
        sid=f"{i:016x}"
        root=m.STORE/"sessions"/sid
        versions=[]
        for n in range(4):
            key=f"{n:016x}"
            folder=root/key
            folder.mkdir(parents=True)
            (folder/"state.json").write_bytes(b"{}")
            (folder/"scene.blend").write_bytes(b"dummy")
            versions.append(dict(id=key,bytes=5,sha256=hashlib.sha256(b"dummy").hexdigest(),
                      state_sha256=hashlib.sha256(b"{}").hexdigest()))
        meta=dict(session=sid,head=key,revision="abc",versions=versions,pins=[versions[1]["id"]])
        if i:meta["temporary_days"]=5
        (root/"history.json").write_text(json.dumps(meta))
    assert m.sweep()["cache_files"]==0
    plan=m.sweep(now=now+40*m.DAY)
    assert plan["cache_files"]==5 and len(plan["temporary"])==1
    assert len(list(m.STORE.rglob("scene.blend")))==8
    assert plan==m.sweep(now=now+40*m.DAY,apply=True)
    assert len(list(m.STORE.rglob("scene.blend")))==7
    assert not (root/versions[2]["id"]/"scene.blend").exists()
    assert len(list(cache.rglob("a.png")))==3
    assert len(list(cache.rglob("sheet.png")))==2
    print("PASS TTL, pins, ordinary sessions, edited and untracked files")

if __name__=="__main__":
    if len(sys.argv)==2 and sys.argv[1]=="fixture" and (Path(__file__).parent.parent/".test-retention").exists():
        check()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/"blenderwrite"
            dest.mkdir()
            (dest.parent/".test-retention").touch()
            for f in Path(__file__).parent.glob("*.py"):shutil.copy2(f,dest/f.name)
            subprocess.run([sys.executable,"-B",dest/Path(__file__).name,"fixture"],check=True)
