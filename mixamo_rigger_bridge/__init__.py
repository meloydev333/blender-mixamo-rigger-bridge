"""Mixamo Rigger Bridge — one-click Mixamo auto-rig for Blender 4.1.
Selected mesh -> OBJ export -> Playwright Mixamo pipeline (auto markers,
rig, FBX download) -> import rigged FBX back.
"""
bl_info = {
    "name": "Mixamo Rigger Bridge",
    "author": "meloydev333",
    "version": (0, 1, 0),
    "blender": (4, 1, 0),
    "location": "3D Viewport > Sidebar > Mixamo",
    "description": "Rig the selected mesh with Adobe Mixamo auto-rigger in one click",
    "category": "Object",
}

import bpy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ADDON_DIR = Path(__file__).parent.resolve()
BRIDGE_DIR = ADDON_DIR.parent / "bridge"
PIPELINE = BRIDGE_DIR / "mixamo_pipeline.py"


def _bridge_root(context):
    s = context.scene.mixamo_bridge
    return Path(s.work_dir) if s.work_dir else (Path.home() / "MixamoBridge")


def _python_exe(context):
    s = context.scene.mixamo_bridge
    if s.python_exe and Path(s.python_exe).exists():
        return s.python_exe
    found = shutil.which("python") or shutil.which("python3")
    return found or sys.executable


class MixamoBridgeSettings(bpy.types.PropertyGroup):
    work_dir: bpy.props.StringProperty(
        name="Work Folder", subtype='DIR_PATH',
        description="Pipeline work/output folder (status.json, screenshots, FBX)",
        default=str(Path.home() / "MixamoBridge"))
    python_exe: bpy.props.StringProperty(
        name="Python", subtype='FILE_PATH',
        description="System Python with playwright installed (NOT Blender's python)")
    headless: bpy.props.BoolProperty(name="Headless browser", default=True,
        description="Run Mixamo in headless Chromium (uncheck to watch)")
    auto_markers: bpy.props.BoolProperty(name="Auto place markers", default=True,
        description="Automatic marker placement with verification")
    status_text: bpy.props.StringProperty(name="Status", default="Idle")


def _poll_status(work):
    try:
        return json.loads((work / "status.json").read_text()).get("stage", "?")
    except Exception:
        return "?"


class MIXAMO_OT_login(bpy.types.Operator):
    bl_idname = "mixamo.login"
    bl_label = "Login to Mixamo (one-time)"
    bl_description = "Open Mixamo in a browser and log in with Adobe. Session is saved."

    def execute(self, context):
        s = context.scene.mixamo_bridge
        work = _bridge_root(context)
        work.mkdir(parents=True, exist_ok=True)
        py = _python_exe(context)
        profile = work / "mixamo_profile"
        cmd = [py, str(PIPELINE), "--login-only", "--profile", str(profile),
               "--workdir", str(work)]
        try:
            subprocess.Popen(cmd)
            s.status_text = "Browser opened - log in with Adobe there"
        except Exception as e:
            self.report({'ERROR'}, f"Failed to launch: {e}")
            return {'CANCELLED'}
        return {'FINISHED'}


class MIXAMO_OT_rig_selected(bpy.types.Operator):
    bl_idname = "mixamo.rig_selected"
    bl_label = "Rig Selected with Mixamo"
    bl_description = "Export selected mesh, auto-rig on Mixamo, import rigged FBX"

    _timer = None
    _proc = None
    _work = None
    _src_name = ""

    def execute(self, context):
        s = context.scene.mixamo_bridge
        obj = context.active_object
        if obj is None or obj.type != 'MESH':
            self.report({'ERROR'}, "Select a mesh object first")
            return {'CANCELLED'}
        work = _bridge_root(context)
        inbox = work / "inbox"
        outdir = work / "rigged"
        inbox.mkdir(parents=True, exist_ok=True)
        outdir.mkdir(parents=True, exist_ok=True)
        self._work = work
        self._src_name = bpy.path.clean_name(obj.name)
        # export selected only as OBJ (Mixamo accepts OBJ; bridge normalizes it)
        obj_path = inbox / (self._src_name + ".obj")
        bpy.ops.wm.obj_export(filepath=str(obj_path), export_selected_objects=True,
                              forward_axis='NEGATIVE_Z', up_axis='Y',
                              apply_modifiers=True, export_materials=False)
        py = _python_exe(context)
        profile = work / "mixamo_profile"
        cmd = [py, str(PIPELINE), "--inputs", str(obj_path),
               "--outdir", str(outdir), "--workdir", str(work),
               "--profile", str(profile)]
        if s.headless:
            cmd.append("--headless")
        if s.auto_markers:
            cmd.append("--auto")
        (work / "status.json").write_text(json.dumps({"stage": "launching"}))
        try:
            flags = 0
            if os.name == 'nt':
                flags = 0x08000000  # CREATE_NO_WINDOW
            self._proc = subprocess.Popen(cmd, creationflags=flags)
        except Exception as e:
            self.report({'ERROR'}, f"Failed to launch bridge: {e}")
            return {'CANCELLED'}
        s.status_text = "Pipeline launched..."
        wm = context.window_manager
        self._timer = wm.event_timer_add(2.0, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        s = context.scene.mixamo_bridge
        if event.type == 'TIMER':
            stage = _poll_status(self._work)
            s.status_text = stage
            for window in context.window_manager.windows:
                for area in window.screen.areas:
                    if area.type == 'VIEW_3D':
                        area.tag_redraw()
            if self._proc is not None and self._proc.poll() is not None:
                context.window_manager.event_timer_remove(self._timer)
                rc = self._proc.returncode
                if rc == 0:
                    fbx = self._work / "rigged" / (self._src_name + "_mixamo_rigged.fbx")
                    if fbx.exists():
                        # Mixamo FBX is centimeter-scale -> import at 100x
                        bpy.ops.import_scene.fbx(filepath=str(fbx), global_scale=100.0)
                        s.status_text = f"Done: imported {fbx.name}"
                        self.report({'INFO'}, f"Rigged FBX imported: {fbx.name}")
                    else:
                        s.status_text = "Pipeline finished but FBX missing"
                else:
                    s.status_text = f"Pipeline failed (exit {rc}) - see work folder"
                    self.report({'WARNING'}, "Mixamo pipeline failed - check work folder")
                return {'FINISHED'}
        return {'PASS_THROUGH'}


class MIXAMO_OT_import_last(bpy.types.Operator):
    bl_idname = "mixamo.import_last"
    bl_label = "Import Last Rigged FBX"
    bl_description = "Import the most recent Mixamo-rigged FBX from the work folder"

    def execute(self, context):
        work = _bridge_root(context)
        fbxs = sorted((work / "rigged").glob("*_mixamo_rigged.fbx"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        if not fbxs:
            self.report({'ERROR'}, "No rigged FBX found yet")
            return {'CANCELLED'}
        bpy.ops.import_scene.fbx(filepath=str(fbxs[0]), global_scale=100.0)
        context.scene.mixamo_bridge.status_text = f"Imported {fbxs[0].name}"
        return {'FINISHED'}


class MIXAMO_OT_open_work(bpy.types.Operator):
    bl_idname = "mixamo.open_work"
    bl_label = "Open Work Folder"
    bl_description = "Open the work folder (status, screenshots, FBX files)"

    def execute(self, context):
        work = _bridge_root(context)
        work.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(work))  # noqa (Windows)
        except Exception:
            import subprocess as sp
            sp.Popen(["xdg-open", str(work)])
        return {'FINISHED'}


class MIXAMO_PT_panel(bpy.types.Panel):
    bl_label = "Mixamo Rigger"
    bl_idname = "MIXAMO_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mixamo"

    def draw(self, context):
        s = context.scene.mixamo_bridge
        col = self.layout.column(align=True)
        col.prop(s, "work_dir")
        col.prop(s, "python_exe")
        row = col.row(align=True)
        row.prop(s, "headless")
        row.prop(s, "auto_markers")
        col.separator()
        col.operator("mixamo.login", icon='URL')
        col.operator("mixamo.rig_selected", icon='ARMATURE_DATA')
        col.operator("mixamo.import_last", icon='IMPORT')
        col.operator("mixamo.open_work", icon='FILE_FOLDER')
        col.separator()
        col.label(text=f"Status: {s.status_text}")


classes = (MixamoBridgeSettings, MIXAMO_OT_login, MIXAMO_OT_rig_selected,
           MIXAMO_OT_import_last, MIXAMO_OT_open_work, MIXAMO_PT_panel)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.mixamo_bridge = bpy.props.PointerProperty(type=MixamoBridgeSettings)


def unregister():
    del bpy.types.Scene.mixamo_bridge
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
