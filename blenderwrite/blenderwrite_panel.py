# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional single-file Blender add-on. Install this file via Install from Disk."""
bl_info = {"name": "Sight & Write", "version": (1, 0, 1), "blender": (4, 2, 0),
           "category": "3D View", "location": "View3D > Sidebar > Sight & Write"}

import bpy
import runpy
from pathlib import Path

SLOT = "_blenderwrite_v20"


class BWPanelPreferences(bpy.types.AddonPreferences):
    bl_idname = __name__
    runtime_dir: bpy.props.StringProperty(
        name="BlenderWrite folder (contains runtime.py)", subtype="DIR_PATH")
    auto_connect: bpy.props.BoolProperty(name="Connect on startup (standard mode only)", default=False)

    def draw(self, context):
        self.layout.prop(self, "runtime_dir")
        if self.runtime_dir.startswith("//"):
            self.layout.label(text="Relative path: uncheck Relative Path or paste an absolute path.", icon="ERROR")
        else:
            self.layout.label(text="Use an absolute folder path. Disable Relative Path in the file browser.")
        self.layout.prop(self, "auto_connect")


def preferences():
    addon = bpy.context.preferences.addons.get(__name__)
    return addon.preferences if addon else None


def connect(trusted=False):
    prefs = preferences()
    if not prefs or not prefs.runtime_dir or prefs.runtime_dir.startswith("//"):
        raise ValueError("Uncheck Relative Path or paste an absolute BlenderWrite folder in add-on preferences")
    folder = Path(prefs.runtime_dir)
    if not folder.is_absolute() or not (folder/"runtime.py").is_file():
        raise ValueError("Invalid BlenderWrite folder")
    if getattr(bpy, SLOT, None):
        raise RuntimeError("Disconnect first")
    runpy.run_path(str(folder/"runtime.py"), init_globals={"TRUSTED": trusted, "PANEL_OWNER": __name__})


class BW_OT_link(bpy.types.Operator):
    bl_idname = "bwpanel.link"
    bl_label = "Connect to BlenderWrite"
    mode: bpy.props.EnumProperty(items=[("STANDARD","Standard",""),("TRUST","Trusted",""),("OFF","Off","")])

    def invoke(self, context, event):
        if self.mode=="TRUST":
            return context.window_manager.invoke_confirm(self,event,
                title="Allow local clients to run arbitrary Python?",
                message="Full access until disconnected, including other files you open.")
        return self.execute(context)

    def execute(self, context):
        try:
            if self.mode=="OFF":
                stop=getattr(bpy,SLOT,None)
                if stop:stop()
            else:
                connect(self.mode=="TRUST")
        except Exception as exc:
            self.report({"ERROR"},str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class BW_PT_link(bpy.types.Panel):
    bl_label="Sight & Write"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Sight & Write"

    def draw(self,context):
        stop=getattr(bpy,SLOT,None)
        if stop:
            self.layout.label(text="Trusted Python" if getattr(stop,"trusted",False) else "Connected")
            self.layout.operator("bwpanel.link",text="Disconnect").mode="OFF"
        else:
            self.layout.operator("bwpanel.link",text="Connect").mode="STANDARD"
            self.layout.operator("bwpanel.link",text="Connect Trusted…").mode="TRUST"


def startup():
    pref=preferences()
    if pref and pref.auto_connect and not getattr(bpy,SLOT,None):
        try:connect(False)
        except Exception as exc:print("Sight & Write:",exc)


classes=(BWPanelPreferences,BW_OT_link,BW_PT_link)


def register():
    for cls in classes:bpy.utils.register_class(cls)
    if not bpy.app.background:
        bpy.app.timers.register(startup,first_interval=1)


def unregister():
    if bpy.app.timers.is_registered(startup):bpy.app.timers.unregister(startup)
    stop=getattr(bpy,SLOT,None)
    if stop and getattr(stop,"panel_owner",None)==__name__:stop()
    for cls in reversed(classes):bpy.utils.unregister_class(cls)
