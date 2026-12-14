# SPDX-License-Identifier: GPL-3.0-or-later
"""Sight 2.3 branch adapter."""
import sys
if len(sys.argv) != 2 or sys.argv[1] not in ("sight", "disconnect"):
    print("Usage: adapter.py sight|disconnect", file=sys.stderr)
    raise SystemExit(2)

import json, inspect as signature
from transport import SIGHT, call, read, HOME, ACTIVE, uuid
if sys.argv[1]=="disconnect":
    (HOME/uuid.UUID(read(ACTIVE)["session"]).hex/"disconnect").touch()
    raise SystemExit
import write_api as write_server
sys.path.insert(0, str(SIGHT.parent))
from sight import server as sight
from maintenance import record

sight.configure_transport(call, record)
names={n for n in vars(sight) if n.startswith("blender_") and callable(getattr(sight,n))}

@sight.server.tool(annotations=sight.READ_ONLY,structured_output=False)
def blender_branch(session:str,revision:str,tool:str,arguments:dict|None=None):
    """Run one existing Sight tool on a Write checkpoint in a hidden Blender. Use the same arguments. Pick uses a prior ID snapshot."""
    if tool not in names:raise ValueError(sorted(names))
    root=write_server.session_root(session)
    with write_server.lock(root):
        meta,src,_=write_server.checkout(root,revision)
        from offline import review
        with review(src,write_server.BLENDER) as offline:
            token=sight.route.set(offline)
            try:
                f=getattr(sight,tool)
                value=sight.invoke(f,arguments)
                tag=json.dumps(dict(session=session,revision=revision,checkpoint=meta["head"],tool=tool,worker_pid=offline.pid,reused=offline.reused))
                return [tag]+(value if isinstance(value,list) else [json.dumps(value,ensure_ascii=False)])
            finally:sight.route.reset(token)
sight.server.run()
