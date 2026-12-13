# SPDX-License-Identifier: GPL-3.0-or-later
"""No changes to user configuration."""
import sys, tempfile
from pathlib import Path
from install import install, VERSION, tomllib

with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)/"Test Project"
    root.mkdir()
    cfg=root/".codex/config.toml"
    install(root)
    install(root)
    assert (root/VERSION/"LICENSE").read_bytes()==Path(__file__).with_name("LICENSE").read_bytes()
    settings=tomllib.loads(cfg.read_text("utf8"))["mcp_servers"]
    for svc in settings.values():
        assert Path(svc["args"][1]).is_file()
    install(root,rollback=True)
    assert not cfg.exists()

with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)
    cfg=root/".codex/config.toml"
    cfg.parent.mkdir()
    initial=b"""[mcp_servers.other]
command = 'other'
[mcp_servers.codex_blender_inspect]
command = 'python'
args = ['old.py']
[mcp_servers.blenderwrite]
command = 'python'
args = ['server.py']
[mcp_servers.blenderwrite.env]
TEST_FLAG = '1'
"""
    cfg.write_bytes(initial)
    install(root,blender=sys.executable)
    after=cfg.read_bytes()
    data=tomllib.loads(after.decode())["mcp_servers"]
    assert data["other"]=={"command":"other"}
    assert data["blenderwrite"]["env"]["TEST_FLAG"]=="1"
    cfg.write_bytes(after+b"\n# local changes")
    try:install(root,rollback=True)
    except ValueError:pass
    else:raise AssertionError("Expected conflict")
    cfg.write_bytes(after)
    install(root,rollback=True)
    assert cfg.read_bytes()==initial
print("PASS new installation, upgrade, rollback and config conflict")
