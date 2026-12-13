# SPDX-License-Identifier: GPL-3.0-or-later
"""Sight 2.2 adds explicit checkpoint targets to installed Sight 2.1."""
import sys
if len(sys.argv) != 2 or sys.argv[1] not in ("sight", "disconnect"):
    print("Usage: adapter.py sight|disconnect", file=sys.stderr)
    raise SystemExit(2)

import json, contextvars, inspect as signature
from transport import SIGHT, call, read, HOME, ACTIVE, uuid
if sys.argv[1]=="disconnect":
    (HOME/uuid.UUID(read(ACTIVE)["session"]).hex/"disconnect").touch()
    raise SystemExit
import server as write_server
del sys.modules['server']
sys.path.insert(0,str(SIGHT))
import server as sight
from pydantic import TypeAdapter
route=contextvars.ContextVar("route",default=call)


def inspect(code,operation=None,settings=None):
    result=route.get()("sight",operation,settings)
    if operation=="status":result["transport"]="branch" if route.get()!=call else "live"
    return result


sight.request_blender=inspect
sight.server._mcp_server.instructions="Sight 2.2. Use blender_branch for a Write checkpoint. Original tools target the live window."
status=sight.blender_visual_status
def version_status():
    return dict(status(),sight_version="2.2.1")
sight.server._tool_manager.get_tool("blender_visual_status").fn=version_status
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
            token=route.set(offline)
            try:
                f=getattr(sight,tool)
                params=signature.signature(f).bind(**(arguments or {}))
                import typing
                hints=typing.get_type_hints(f,globalns=vars(sight),include_extras=True)
                args={k:TypeAdapter(hints[k]).validate_python(v) for k,v in params.arguments.items()}
                value=version_status() if tool=="blender_visual_status" else f(**args)
                tag=json.dumps(dict(session=session,revision=revision,checkpoint=meta["head"],tool=tool))
                return [tag]+(value if isinstance(value,list) else [json.dumps(value,ensure_ascii=False)])
            finally:route.reset(token)
sight.server.run()
