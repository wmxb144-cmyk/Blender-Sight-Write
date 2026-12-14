# SPDX-License-Identifier: GPL-3.0-or-later
"""Install only the two MCP services in the chosen project. Python 3.11+."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import tomllib

BASE = Path(__file__).resolve().parent
VERSION = "blender-tools-2.3.1"
FILES = {
    "blenderwrite": "test_maintenance maintenance blenderwrite_panel write_api adapter connect connect_trusted daemon extras live offline operations pack paths pool review runtime server templates transport verify worker",
    "sight": "__init__ validators audit capture_runtime capture check compose_sheet fingerprint object_preview passes review_sheet scope server share/connect_blender",
}


def sources():
    for directory, names in FILES.items():
        for name in names.split():
            yield Path(directory) / (name + ".py")


def update(source, dest, python, blender):
    text = source.decode("utf-8-sig")
    original = tomllib.loads(text)
    services = original.get("mcp_servers", {})
    old_store=services.get("blenderwrite",{}).get("env",{}).get("BW_STORE")
    if old_store and Path(old_store).resolve()!=dest.parent/"BlenderWrite-data":
        raise ValueError("Custom checkpoint directory detected. Review migration before installing.")
    expected = {}
    for name, script, tail, timeout in [
        ("codex_blender_inspect", "adapter.py", ["sight"], 180),
        ("blenderwrite", "server.py", [], 480),
    ]:
        args = ["-B", str(dest/"blenderwrite"/script), *tail]
        expected[name] = args
        values = dict(command=str(python), args=args, tool_timeout_sec=timeout)
        if name not in services:
            text += "\n[mcp_servers." + name + "]\nstartup_timeout_sec = 30\n"
            for k,v in values.items():
                text += f"{k} = {json.dumps(v,ensure_ascii=False)}\n"
        else:
            match = re.search(r"(?ms)^\[mcp_servers\."+name+r"\][^\n]*\n.*?(?=^\[|\Z)",text)
            if not match:
                raise ValueError("Unsupported config layout for "+name)
            section = match.group()
            for k,v in values.items():
                line = k+" = "+json.dumps(v,ensure_ascii=False)
                section,count = re.subn(r"(?m)^"+k+r"[ \t]*=.*?(?=\r?$)",lambda m:line,section)
                if not count:
                    section += "\n"+line+"\n"
            text = text[:match.start()]+section+text[match.end():]
        if blender:
            key = "mcp_servers."+name+".env"
            if "env" not in services.get(name,{}):
                text += "\n["+key+"]\n"
            match = re.search(r"(?ms)^\["+re.escape(key)+r"\][^\n]*\n.*?(?=^\[|\Z)",text)
            if not match:
                raise ValueError("Unsupported environment layout")
            item = "BW_BLENDER = "+json.dumps(str(blender),ensure_ascii=False)
            block,n = re.subn(r"(?m)^BW_BLENDER[ \t]*=.*?(?=\r?$)",lambda m:item,match.group())
            if not n:block+="\n"+item+"\n"
            text=text[:match.start()]+block+text[match.end():]
    after = tomllib.loads(text)
    for name,args in expected.items():
        section=after["mcp_servers"][name]
        if section["args"]!=args or section["command"]!=str(python):
            raise ValueError("Unexpected service configuration")
    for name,section in services.items():
        if name not in expected and after["mcp_servers"][name]!=section:
            raise ValueError("Unrelated MCP changed")
    return text.encode("utf8")


def install(project, rollback=False, python=None, blender=None):
    project=Path(project).resolve()
    if not project.is_dir():
        raise ValueError("Choose an existing project directory")
    dest=project/VERSION
    cfg=project/".codex"/"config.toml"
    backup=cfg.parent/(VERSION+".backup.json")
    now=cfg.read_bytes() if cfg.exists() else None
    if backup.exists():
        record=json.loads(backup.read_bytes())
        old=record["before"]
        old=None if old is None else old.encode("utf8")
        if now not in (old, record["installed"].encode("utf8")):
            raise ValueError("Configuration has changed. Preserving your edits.")
    else:
        if rollback:raise ValueError("No backup for this version")
        old=now
    if rollback:
        final=old
    else:
        python=Path(python or sys.executable).absolute()
        if not python.is_file():raise FileNotFoundError(python)
        if blender:
            blender=Path(blender).resolve()
            if not blender.is_file():raise FileNotFoundError(blender)
        final=update(old or b"",dest,python,blender)
        if backup.exists() and record["installed"].encode("utf8")!=final:
            raise ValueError("Existing backup belongs to a different installation")
        for f in [*sources(),Path("LICENSE"),Path("README.md"),Path("requirements.txt"),Path("requirements-lock.txt"),Path("mcp_config.example.json")]:
            path=dest/f
            if not path.resolve().is_relative_to(project):raise ValueError(path)
            data=(BASE/f).read_bytes()
            if path.exists() and path.read_bytes()!=data:raise ValueError("Preserved local edits: "+str(f))
            if not path.exists():
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open("xb") as out:out.write(data)
        cfg.parent.mkdir(exist_ok=True)
        if not backup.exists():
            with backup.open("x",encoding="utf8") as out:
                json.dump(dict(before=old.decode("utf8") if old is not None else None,installed=final.decode("utf8")),out)
    if now!=final:
        if (cfg.read_bytes() if cfg.exists() else None)!=now:raise ValueError("Concurrent edit")
        if final is None:cfg.unlink()
        else:
            with tempfile.NamedTemporaryFile(dir=cfg.parent,delete=False) as out:out.write(final)
            os.replace(out.name,cfg)
    print("Configuration restored" if rollback else "Reopen project, run "+str(dest/"blenderwrite"/"connect.py"))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--project",default=os.getenv("BW_PROJECT","."))
    p.add_argument("--python",default=os.getenv("BW_PYTHON"))
    p.add_argument("--blender",default=os.getenv("BW_BLENDER"))
    p.add_argument("--rollback",action="store_true")
    opt=p.parse_args()
    install(opt.project,opt.rollback,opt.python,opt.blender)
