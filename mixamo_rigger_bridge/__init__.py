"""UBER-RIGGER - one-click Mixamo auto-rig for Blender 4.1.
Select mesh -> OBJ export -> Mixamo auto-rigger in a visible browser
(you place markers, click NEXT) -> rigged FBX download -> import back
with the original materials. Plus one-click arm/leg IK with pole targets.
"""
bl_info = {
    "name": "UBER-RIGGER",
    "author": "meloydev333",
    "version": (0, 7, 2),
    "blender": (4, 1, 0),
    "location": "3D Viewport > Sidebar > UBER-RIGGER",
    "description": "Rig the selected mesh with Adobe Mixamo auto-rigger in one click, then add arm/leg IK",
    "category": "Object",
}

import bpy
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

ADDON_NAME = "mixamo_rigger_bridge"

ADDON_DIR = Path(__file__).parent.resolve()
# Pipeline ships INSIDE the addon so the installable zip works. Fall back
# to the repo-checkout layout (../bridge/) for dev.
PIPELINE_CANDIDATES = [
    ADDON_DIR / "mixamo_pipeline.py",
    ADDON_DIR.parent / "bridge" / "mixamo_pipeline.py",
]


def _find_pipeline():
    for p in PIPELINE_CANDIDATES:
        if p.is_file():
            return p
    return PIPELINE_CANDIDATES[0]


PIPELINE = _find_pipeline()

TOTAL_STEPS = 5

# Fallback labels for status files written by older pipelines (no step keys).
# NOTE: order matters - more specific prefixes must come first.
_STAGE_FALLBACK = [
    ("done_with_failures", 5, "Done with failures"),
    ("failures", 5, "Done with failures"),
    ("all_done", 5, "Done"),
    ("launching", 1, "Launching"),
    ("browser_closed", 1, "Browser closed - retry"),
    ("profile_busy", 1, "Profile busy - close other browser"),
    ("need_login", 1, "Waiting for login"),
    ("login_ok", 1, "Logged in"),
    ("upload", 1, "Uploading"),
    ("need_manual", 2, "Check markers, click NEXT"),
    ("manual_markers", 2, "Place markers, click NEXT"),
    ("markers_rejected", 2, "Mixamo rejected markers - retry"),
    ("markers", 2, "Placing markers"),
    ("change_character", 3, "Confirming character"),
    ("review", 3, "Confirming rig"),
    ("rigging", 3, "Rigging"),
    ("download", 4, "Downloading FBX"),
    ("failed", 4, "Failed"),
    ("done", 4, "Downloaded"),
]


def _prefs(context):
    try:
        return context.preferences.addons[ADDON_NAME].preferences
    except Exception:
        return None


def _bridge_root(context):
    p = _prefs(context)
    d = getattr(p, "work_dir", "") if p is not None else ""
    return Path(d) if d else (Path.home() / "MixamoBridge")


def _python_exe(context):
    p = _prefs(context)
    d = getattr(p, "python_exe", "") if p is not None else ""
    if d and Path(d).exists():
        return d
    found = shutil.which("python") or shutil.which("python3")
    return found or sys.executable


def _read_status(work):
    try:
        d = json.loads((work / "status.json").read_text())
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _stage_info(d):
    """(step, label) from a status dict, with fallback parsing of stage."""
    try:
        step = int(d.get("step", 0))
    except Exception:
        step = 0
    label = d.get("label") or ""
    stage = str(d.get("stage", "") or "")
    if step < 1 or step > TOTAL_STEPS or not label:
        for prefix, fstep, flabel in _STAGE_FALLBACK:
            if prefix in stage:
                if step < 1 or step > TOTAL_STEPS:
                    step = fstep
                if not label:
                    extra = stage.split(":", 1)[1] if ":" in stage else ""
                    label = f"{flabel} {extra}".strip()
                break
        else:
            if step < 1 or step > TOTAL_STEPS:
                step = 0
            if not label:
                label = stage.replace("_", " ").replace(":", " - ") or "Idle"
    try:
        pct = int(d.get("pct", round(step / TOTAL_STEPS * 100)))
    except Exception:
        pct = 0
    return max(0, min(TOTAL_STEPS, step)), label, max(0, min(100, pct))


def _bar(pct, width=14):
    fill = int(round(pct / 100 * width))
    return "█" * fill + "░" * (width - fill) + f"  {pct}%"


class MixamoBridgeSettings(bpy.types.PropertyGroup):
    remove_original: bpy.props.BoolProperty(name="Remove original mesh", default=False,
        description="Delete the original unrigged mesh after the rigged FBX is imported")
    status_text: bpy.props.StringProperty(name="Status", default="Idle")
    step_text: bpy.props.StringProperty(name="Step", default="Idle")
    progress_pct: bpy.props.IntProperty(name="Progress", default=0, min=0, max=100,
        subtype='PERCENTAGE')
    is_running: bpy.props.BoolProperty(name="Running", default=False)


class UBERRiggerPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_NAME
    work_dir: bpy.props.StringProperty(
        name="Work Folder", subtype='DIR_PATH',
        description="Pipeline work/output folder (status.json, screenshots, FBX)",
        default=str(Path.home() / "MixamoBridge"))
    python_exe: bpy.props.StringProperty(
        name="Python", subtype='FILE_PATH',
        description="System Python with playwright installed (NOT Blender's python)")

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "work_dir")
        layout.prop(self, "python_exe")
        row = layout.row(align=True)
        row.operator("mixamo.login", icon='URL')
        row.operator("mixamo.purge_cache", icon='TRASH')


class MIXAMO_OT_login(bpy.types.Operator):
    bl_idname = "mixamo.login"
    bl_label = "Login to Mixamo (one-time)"
    bl_description = "Open Mixamo in a browser and log in with Adobe. Session is saved."

    def execute(self, context):
        work = _bridge_root(context)
        work.mkdir(parents=True, exist_ok=True)
        if not PIPELINE.is_file():
            self.report({'ERROR'},
                        f"Pipeline not found: {PIPELINE} - reinstall the addon from dist zip")
            return {'CANCELLED'}
        py = _python_exe(context)
        profile = work / "mixamo_profile"
        cmd = [py, str(PIPELINE), "--login-only", "--profile", str(profile),
               "--workdir", str(work)]
        try:
            subprocess.Popen(cmd)
        except Exception as e:
            self.report({'ERROR'}, f"Failed to launch: {e}")
            return {'CANCELLED'}
        return {'FINISHED'}


class MIXAMO_OT_rig_selected(bpy.types.Operator):
    bl_idname = "mixamo.rig_selected"
    bl_label = "Rig Selected with Mixamo"
    bl_description = "Export selected mesh, place markers in Mixamo, get rigged FBX back"

    _timer = None
    _proc = None
    _work = None
    _src_name = ""
    _src_obj = ""
    _last = None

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
        self._src_obj = obj.name
        self._last = None
        # export selected only as OBJ. Materials are skipped for the upload
        # (Mixamo ignores them) and restored from the original on import.
        obj_path = inbox / (self._src_name + ".obj")
        bpy.ops.wm.obj_export(filepath=str(obj_path), export_selected_objects=True,
                              forward_axis='NEGATIVE_Z', up_axis='Y',
                              apply_modifiers=True, export_materials=False)
        if not PIPELINE.is_file():
            self.report({'ERROR'},
                        f"Pipeline not found: {PIPELINE} - reinstall the addon from dist zip")
            return {'CANCELLED'}
        py = _python_exe(context)
        profile = work / "mixamo_profile"
        cmd = [py, str(PIPELINE), "--inputs", str(obj_path),
               "--outdir", str(outdir), "--workdir", str(work),
               "--profile", str(profile)]
        (work / "status.json").write_text(json.dumps(
            {"stage": "launching", "step": 1, "total": TOTAL_STEPS,
             "pct": 5, "label": "Launching pipeline (1/5)"}))
        try:
            flags = 0
            if os.name == 'nt':
                flags = 0x08000000  # CREATE_NO_WINDOW
            self._proc = subprocess.Popen(cmd, creationflags=flags)
        except Exception as e:
            self.report({'ERROR'}, f"Failed to launch bridge: {e}")
            return {'CANCELLED'}
        s.is_running = True
        s.step_text = f"Step 1/{TOTAL_STEPS} - Uploading"
        s.progress_pct = 5
        s.status_text = "Pipeline launched..."
        wm = context.window_manager
        self._timer = wm.event_timer_add(5.0, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        s = context.scene.mixamo_bridge
        if event.type == 'TIMER':
            # calm refresh: update the panel only when something changed
            key = _stage_info(_read_status(self._work))
            if key != self._last:
                self._last = key
                step, label, pct = key
                if step:
                    s.step_text = f"Step {step}/{TOTAL_STEPS} - {label}"
                    s.progress_pct = pct
                s.status_text = label
                for window in context.window_manager.windows:
                    for area in window.screen.areas:
                        if area.type == 'VIEW_3D':
                            area.tag_redraw()
            if self._proc is not None and self._proc.poll() is not None:
                context.window_manager.event_timer_remove(self._timer)
                s.is_running = False
                rc = self._proc.returncode
                if rc == 0:
                    fbx = self._work / "rigged" / (self._src_name + "_mixamo_rigged.fbx")
                    if fbx.exists():
                        # Mixamo FBX is centimeter-scale -> import at 100x
                        orig = context.scene.objects.get(self._src_obj)
                        orig_mats = ([sl.material for sl in orig.material_slots]
                                     if orig is not None else [])
                        before = set(context.scene.objects)
                        bpy.ops.import_scene.fbx(filepath=str(fbx), global_scale=100.0)
                        # drop Mixamo's useless *_End leaf bones (head/toes)
                        for o in context.scene.objects:
                            if o not in before and o.type == 'ARMATURE':
                                n = _strip_end_bones(context, o)
                                if n:
                                    print(f"UBER-RIGGER: stripped {n} leaf bones")
                        # put the ORIGINAL materials on the rigged meshes
                        if orig_mats:
                            for o in context.scene.objects:
                                if o not in before and o.type == 'MESH':
                                    o.data.materials.clear()
                                    for m in orig_mats:
                                        if m is not None:
                                            o.data.materials.append(m)
                        if s.remove_original and orig is not None:
                            bpy.data.objects.remove(orig, do_unlink=True)
                            self.report({'INFO'},
                                        f"Rigged FBX imported, original removed: {fbx.name}")
                        else:
                            self.report({'INFO'}, f"Rigged FBX imported: {fbx.name}")
                        s.step_text = f"Step {TOTAL_STEPS}/{TOTAL_STEPS} - Done"
                        s.progress_pct = 100
                        s.status_text = f"Imported {fbx.name}"
                    else:
                        s.step_text = f"Step 4/{TOTAL_STEPS} - Finished, FBX missing"
                        s.status_text = "Pipeline finished but FBX missing"
                elif rc == 4:
                    s.step_text = "Browser closed"
                    s.status_text = "You closed the browser - hit Rig Selected to retry"
                    self.report({'WARNING'}, "Browser closed - hit Rig Selected to retry")
                else:
                    s.step_text = "Failed - see work folder"
                    s.status_text = f"Pipeline failed (exit {rc}) - open Work Folder > screenshots"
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
        before = set(context.scene.objects)
        bpy.ops.import_scene.fbx(filepath=str(fbxs[0]), global_scale=100.0)
        for o in context.scene.objects:
            if o not in before and o.type == 'ARMATURE':
                _strip_end_bones(context, o)
        s = context.scene.mixamo_bridge
        s.step_text = f"Step {TOTAL_STEPS}/{TOTAL_STEPS} - Imported"
        s.progress_pct = 100
        s.status_text = f"Imported {fbxs[0].name}"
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


class MIXAMO_OT_purge_cache(bpy.types.Operator):
    bl_idname = "mixamo.purge_cache"
    bl_label = "Purge Cache"
    bl_description = ("Delete pipeline cache (inbox + normalized OBJs, screenshots, "
                      "downloaded models). Keeps rigged FBX files and the login session.")

    def execute(self, context):
        work = _bridge_root(context)
        freed, n = 0, 0
        for sub in ("inbox", "normalized", "screenshots", "models"):
            d = work / sub
            if not d.is_dir():
                continue
            for f in d.rglob("*"):
                if f.is_file():
                    try:
                        freed += f.stat().st_size
                        f.unlink()
                        n += 1
                    except Exception:
                        pass
        mb = freed / (1024 * 1024)
        self.report({'INFO'}, f"Cache purged: {n} files, {mb:.1f} MB freed")
        return {'FINISHED'}


# ---------------------------------------------------------------- IK setup ---
_MIX_PREFIXES = ("mixamorig:",)


def _find_bone(bones, suffix):
    for b in bones:
        if b.name.endswith(suffix):
            return b.name
    return None


def _strip_end_bones(context, arm_obj):
    """Remove Mixamo's useless *_End leaf bones (HeadTop_End, Toe_Ends).

    They carry no skinning and only clutter the rig/IK. Returns count."""
    if arm_obj is None or arm_obj.type != 'ARMATURE':
        return 0
    prev_active = context.view_layer.objects.active
    prev_mode = context.mode if hasattr(context, "mode") else "OBJECT"
    try:
        bpy.ops.object.mode_set(mode='OBJECT')
    except Exception:
        pass
    context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm_obj.data.edit_bones
    dead = [b for b in eb if b.name.endswith("_End")]
    for b in dead:
        eb.remove(b)
    n = len(dead)
    bpy.ops.object.mode_set(mode='OBJECT')
    if prev_active is not None:
        try:
            context.view_layer.objects.active = prev_active
        except Exception:
            pass
    return n


def _widget_ball(name, radius, coll):
    me = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, me)
    coll.objects.link(obj)
    import bmesh
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=1, radius=radius)
    bm.to_mesh(me)
    bm.free()
    return obj


class MIXAMO_OT_setup_ik(bpy.types.Operator):
    bl_idname = "mixamo.setup_ik"
    bl_label = "Setup Arm/Leg IK"
    bl_description = ("One-click IK for arms and legs with pole targets. "
                      "Select the rigged armature first.")

    def execute(self, context):
        import mathutils
        arm_obj = context.active_object
        if arm_obj is None or arm_obj.type != 'ARMATURE':
            self.report({'ERROR'}, "Select the rigged armature first")
            return {'CANCELLED'}
        arm = arm_obj.data
        sides = (("Left", "L"), ("Right", "R"))
        chains = {}
        missing = []
        for sfx, _ in sides:
            chains[(sfx, "arm")] = (f"{sfx}Arm", f"{sfx}ForeArm", f"{sfx}Hand")
            chains[(sfx, "leg")] = (f"{sfx}UpLeg", f"{sfx}Leg", f"{sfx}Foot")
        need = {}
        for key, names in chains.items():
            found = [_find_bone(arm.bones, n) for n in names]
            if any(f is None for f in found):
                missing.append(f"{key}: {names}")
            need[key] = found
        if missing:
            self.report({'ERROR'}, f"Not a Mixamo rig, missing bones: {missing}")
            return {'CANCELLED'}

        # reference frame from the rig itself: up = hips->head side of things,
        # forward = toe direction, side = left ankle - right ankle
        def V(bname, attr="head"):
            b = arm.bones[bname]
            v = b.head_local if attr == "head" else b.tail_local
            return mathutils.Vector(v)

        hips = _find_bone(arm.bones, "Hips")
        lupleg = need[("Left", "leg")][0]
        lleg = need[("Left", "leg")][1]
        lfoot = need[("Left", "leg")][2]
        rupleg = need[("Right", "leg")][0]
        rleg = need[("Right", "leg")][1]
        rfoot = need[("Right", "leg")][2]
        ankle_mid = (V(lleg) + V(rleg)) / 2
        up = (V(hips) - ankle_mid).normalized()
        toe = ((V(lfoot, "tail") - V(lfoot)) + (V(rfoot, "tail") - V(rfoot)))
        fwd = (toe - up * toe.dot(up))
        fwd = fwd.normalized() if fwd.length > 1e-6 else mathutils.Vector((0, 0, 1))
        leg_len = (V(hips) - ankle_mid).length
        pole_d = min(0.6, max(0.2, 0.45 * leg_len))

        # rebuild: drop our old bones + constraints first (re-runnable)
        bpy.ops.object.mode_set(mode='OBJECT')
        for pb in list(arm_obj.pose.bones):
            for c in [c for c in pb.constraints if c.name.startswith("UBER_")]:
                pb.constraints.remove(c)
        bpy.ops.object.mode_set(mode='EDIT')
        eb = arm.edit_bones
        for b in [b for b in eb if b.name.startswith("IK.")]:
            eb.remove(b)
        handles, poles = {}, {}

        def make(name, head, tail, roll=0.0):
            nb = eb.new(name)
            nb.head = mathutils.Vector(head)
            nb.tail = mathutils.Vector(tail)
            nb.roll = roll
            nb.use_deform = False
            return nb

        for sfx, tag in sides:
            upper, mid, end = need[(sfx, "arm")]
            eu, em, ee = (eb[n] for n in (upper, mid, end))
            # NOTE: Blender 4.1 IK targets the target bone's TAIL by default
            # (use_tail). A full-size hand clone puts that point 30cm away at
            # the fingertips and the solver gives up - so the handle is a
            # SHORT nub at the joint, oriented like the hand (keeps the
            # CopyRot offset clean). Display size comes from the gizmo anyway.
            hlen = max(0.03, 0.09 * leg_len)
            hdir = (ee.tail - ee.head)
            hdir = hdir.normalized() if hdir.length > 1e-6 else mathutils.Vector((0, 0, 1))
            h = make(f"IK.Hand.{tag}", ee.head, ee.head + hdir * hlen, ee.roll)
            handles[(sfx, "arm")] = h.name
            # Arms get NO pole bone. Mixamo arms rest perfectly straight, and
            # Blender's IK will not accept a pole target on a straight chain -
            # the elbow stays locked no matter where the pole is or what the
            # pole angle is (verified on a real rig: fold frozen at 1.1cm for
            # every pole position/angle). The elbow direction is seeded below
            # instead, which works reliably.
        for sfx, tag in sides:
            upper, mid, end = need[(sfx, "leg")]
            eu, em, ee = (eb[n] for n in (upper, mid, end))
            hlen = max(0.03, 0.09 * leg_len)
            hdir = (ee.tail - ee.head)
            hdir = hdir.normalized() if hdir.length > 1e-6 else mathutils.Vector((0, 0, 1))
            h = make(f"IK.Foot.{tag}", ee.head, ee.head + hdir * hlen, ee.roll)
            handles[(sfx, "leg")] = h.name
            pp = em.head + fwd * pole_d
            p = make(f"IK.Pole.Knee.{tag}", pp, pp + mathutils.Vector((0, 0.06, 0)))
            poles[(sfx, "leg")] = p.name
        # NOTE: rest bones are left UNTOUCHED. Rotating a bone's rest matrix
        # (the old "pre-bend" trick) re-maps its bind pose and shears the
        # skinned mesh at the shoulder/elbow - that was the twisting.
        #
        # DO disconnect the arm chain. Mixamo builds LeftArm/ForeArm with
        # use_connect=True (heads welded to the parent); Blender's IK silently
        # refuses to solve a connected chain that also has a pole target, so
        # the limb just stays rigid. The legs are already unconnected, which
        # is why knees bent and elbows didn't. Disconnecting leaves every
        # head/tail exactly where it is - rest pose and skinning untouched.
        for key in list(handles):
            if key[1] != "arm":
                continue
            for _bn in need[key][:2]:
                eb[_bn].use_connect = False
        bpy.ops.object.mode_set(mode='POSE')

        for key in list(handles):
            _upper, mid, end = need[key]
            hname = handles[key]
            pb = arm_obj.pose.bones[mid]
            ik = pb.constraints.new('IK')
            ik.name = "UBER_IK"
            ik.target = arm_obj
            ik.subtarget = hname  # NOTE: IK uses 'subtarget' (no underscore)
            ik.chain_count = 2
            # Arms: no pole target (see note where the handle is created).
            # Legs: pole target steers the knee.
            if key[1] == "leg":
                ik.pole_target = arm_obj
                ik.pole_subtarget = poles[key]
            # No stretching: if the target is out of reach the chain must FOLD
            # rather than silently straighten itself (that "stretch to a
            # straight line" is what made some rigs look rigid/twisted).
            ik.use_stretch = False
            # NO copy-rotation on the hand/foot: it follows the forearm/shin as
            # a child, so the wrist always matches the chain twist (no shearing
            # at the joint). Forcing a fixed world orientation is what made the
            # hand look wrenched around.

        # Elbow direction (arms) + pole angles (legs).
        #
        # ARMS have no pole, so the elbow folds along the plane the solver
        # starts from. We pick that plane deliberately: try a few tiny pose
        # rotations on the upper arm, measure where the elbow actually goes
        # when the handle is pulled, and keep the seed that sends the elbow
        # BACKWARD (elbows bend behind the body, knees in front). The winning
        # seed is left applied - it is a pose, not a rest change, so the
        # skinned mesh is unaffected.
        #
        # LEGS already bend visibly at rest, so the pole solve works; keep it.
        dg = context.evaluated_depsgraph_get()
        _back = (-fwd).normalized()
        ARM_SEEDS = [("X", 10), ("X", -10), ("Y", 10), ("Y", -10), ("Z", 10), ("Z", -10)]
        for key in list(handles):
            upper, mid, end = need[key]
            pb = arm_obj.pose.bones[mid]
            ik = next(c for c in pb.constraints if c.name == "UBER_IK")
            hpb = arm_obj.pose.bones[handles[key]]
            root_head = mathutils.Vector(arm.bones[upper].head_local)
            handle_head = mathutils.Vector(arm.bones[handles[key]].head_local)
            _loc = hpb.bone.matrix_local.inverted().to_3x3()
            pull = _loc @ ((root_head - handle_head) * 0.22)

            if key[1] == "arm":
                upb = arm_obj.pose.bones[upper]
                upb.rotation_mode = 'XYZ'
                best = None
                for axis, sdeg in ARM_SEEDS:
                    rot = [0.0, 0.0, 0.0]
                    rot["XYZ".index(axis)] = math.radians(sdeg)
                    upb.rotation_euler = rot
                    dg.update()
                    hpb.location = pull
                    dg.update()
                    ev = arm_obj.evaluated_get(dg)
                    sh = ev.pose.bones[upper].matrix.to_translation()
                    wr = ev.pose.bones[end].matrix.to_translation()
                    el = ev.pose.bones[mid].matrix.to_translation()
                    swing = el - (sh + wr) / 2.0
                    hpb.location = (0.0, 0.0, 0.0)
                    dg.update()
                    if swing.length < 1e-4:
                        continue
                    score = swing.normalized().dot(_back)
                    if best is None or score > best[0]:
                        best = (score, axis, sdeg)
                # leave the winning seed applied (fold plane hint)
                upb.rotation_euler = (0.0, 0.0, 0.0)
                if best is not None:
                    rot = [0.0, 0.0, 0.0]
                    rot["XYZ".index(best[1])] = math.radians(best[2])
                    upb.rotation_euler = rot
                print(f"UBER-RIGGER: {mid} elbow seed="
                      f"{best[1]}{best[2]:+d} (backward fit {best[0]:+.2f})"
                      if best else f"UBER-RIGGER: {mid} elbow seed none")
                continue

            # LEGS: probe the pole angle.
            pole_local = mathutils.Vector(arm.bones[poles[key]].head_local)
            hpb.location = pull
            cands = []
            for deg in range(0, 360, 15):
                ik.pole_angle = math.radians(deg)
                dg.update()
                ev = arm_obj.evaluated_get(dg)
                sh = ev.pose.bones[upper].matrix.to_translation()
                wr = ev.pose.bones[end].matrix.to_translation()
                el = ev.pose.bones[mid].matrix.to_translation()
                chord_mid = (sh + wr) / 2.0
                swing = el - chord_mid
                pd = pole_local - chord_mid
                if swing.length > 1e-5 and pd.length > 1e-5:
                    align = swing.normalized().dot(pd.normalized())
                else:
                    align = -2.0
                cands.append((align, swing.length, deg))
            max_fold = max(c[1] for c in cands)
            usable = [c for c in cands if c[1] >= max(0.01, max_fold * 0.7)] or cands
            best = max(usable, key=lambda c: (round(c[0], 2), c[1]))
            ik.pole_angle = math.radians(best[2])
            hpb.location = (0.0, 0.0, 0.0)
            print(f"UBER-RIGGER: {mid} pole={best[2]} deg "
                  f"align={best[0]:+.2f} fold={best[1]:.3f}")
        dg.update()

        # collections: "IK Controls" (visible, colored) + "Mixamo Body"
        def coll(name):
            c = arm.collections.get(name)
            return c if c is not None else arm.collections.new(name)

        ik_coll = coll("IK Controls")
        body_coll = coll("Mixamo Body")
        for b in arm.bones:
            if b.name.startswith("IK."):
                try:
                    ik_coll.assign(b)
                except Exception:
                    pass
            else:
                try:
                    body_coll.assign(b)
                except Exception:
                    pass
        for key in list(handles):
            try:
                arm_obj.pose.bones[handles[key]].color_palette = 'THEME04'
            except Exception:
                pass
        for key in list(poles):
            try:
                arm_obj.pose.bones[poles[key]].color_palette = 'THEME01'
            except Exception:
                pass

        # custom gizmo shapes (wire), tucked into a hidden collection
        wcoll = bpy.data.collections.get("UBER Widgets")
        if wcoll is None:
            wcoll = bpy.data.collections.new("UBER Widgets")
        if wcoll.name not in context.scene.collection.children:
            context.scene.collection.children.link(wcoll)
        wcoll.hide_viewport = True
        wcoll.hide_render = True
        # small plain spheres, auto-scaled to the character - one for all
        # handles (yellow), one for all pole targets (red). Rebuilt each run
        # so re-setup never piles up .001 duplicates.
        for _old in [bpy.data.objects.get(n) for n in ("WGT_Handle", "WGT_Pole")]:
            if _old is not None:
                try:
                    bpy.data.objects.remove(_old, do_unlink=True)
                except Exception:
                    pass
        handle_r = round(max(0.02, 0.055 * leg_len), 4)
        pole_r = round(max(0.015, 0.035 * leg_len), 4)
        w_hand = _widget_ball("WGT_Handle", handle_r, wcoll)
        w_pole = _widget_ball("WGT_Pole", pole_r, wcoll)
        for o in (w_hand, w_pole):
            o.display_type = 'WIRE'
            o.hide_select = True
        for key in list(handles):
            hp = arm_obj.pose.bones[handles[key]]
            hp.custom_shape = w_hand
            hp.use_custom_shape_bone_size = False
            try:
                hp.custom_shape_wire = True
            except Exception:
                pass
        for key in list(poles):
            pp = arm_obj.pose.bones[poles[key]]
            pp.custom_shape = w_pole
            pp.use_custom_shape_bone_size = False
            try:
                pp.custom_shape_wire = True
            except Exception:
                pass

        bpy.ops.object.mode_set(mode='OBJECT')
        self.report({'INFO'},
                    "IK ready: 4 handles + 2 knee poles (collections: IK Controls / Mixamo Body)")
        return {'FINISHED'}


class MIXAMO_PT_panel(bpy.types.Panel):
    bl_label = "UBER-RIGGER"
    bl_idname = "MIXAMO_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "UBER-RIGGER"

    def draw(self, context):
        s = context.scene.mixamo_bridge
        layout = self.layout

        run = layout.box()
        run.label(text="Rig", icon='PLAY')
        go = run.column(align=True)
        go.enabled = not s.is_running
        go.operator("mixamo.rig_selected", icon='ARMATURE_DATA')
        go.operator("mixamo.setup_ik", icon='BONE_DATA')
        row2 = run.row(align=True)
        row2.operator("mixamo.import_last", icon='IMPORT')
        row2.operator("mixamo.open_work", icon='FILE_FOLDER')

        prog = layout.box()
        icon = ('CHECKMARK' if s.progress_pct >= 100 and not s.is_running
                else 'TIME' if s.is_running else 'INFO')
        prog.label(text="Progress", icon=icon)
        prog.label(text=s.step_text, icon='ARROW_LEFTRIGHT')
        if hasattr(prog, "progress"):
            try:
                prog.progress(factor=s.progress_pct / 100.0, text=f"{s.progress_pct}%")
            except Exception:
                prog.label(text=_bar(s.progress_pct))
        else:
            prog.label(text=_bar(s.progress_pct))
        detail = prog.column(align=True)
        detail.label(text=s.status_text if len(s.status_text) < 48 else s.status_text[:47] + "…")


classes = (MixamoBridgeSettings, UBERRiggerPreferences, MIXAMO_OT_login,
           MIXAMO_OT_rig_selected, MIXAMO_OT_import_last, MIXAMO_OT_open_work,
           MIXAMO_OT_purge_cache, MIXAMO_OT_setup_ik, MIXAMO_PT_panel)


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
