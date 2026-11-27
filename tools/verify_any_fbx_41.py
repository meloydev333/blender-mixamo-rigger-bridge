import bpy, sys
SRC = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else ""
FBX = SRC
OUT = FBX.replace(".fbx", "_bl41.blend")
SHOT = FBX.replace(".fbx", "_proof.png")

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
for coll in (bpy.data.meshes, bpy.data.armatures, bpy.data.actions):
    for x in list(coll):
        try: coll.remove(x)
        except Exception: pass

print("Importing", FBX, flush=True)
bpy.ops.import_scene.fbx(filepath=FBX, global_scale=100.0)
mesh = [o for o in bpy.context.scene.objects if o.type == 'MESH']
arm = [o for o in bpy.context.scene.objects if o.type == 'ARMATURE']
print(f"MESHES={[(o.name, len(o.data.vertices)) for o in mesh]}", flush=True)
print(f"ARMATURES={[(o.name, len(o.data.bones)) for o in arm]}", flush=True)
for o in mesh:
    print(f"{o.name}: groups={len(o.vertex_groups)} mods={[m.type for m in o.modifiers]}", flush=True)
if arm:
    print("BONES:", len(arm[0].data.bones), flush=True)

bpy.ops.object.camera_add(location=(0, -4.2, 1.4), rotation=(1.32, 0, 0))
bpy.context.scene.camera = bpy.context.view_layer.objects.active
bpy.ops.object.light_add(type='SUN', location=(2, -3, 4))
scene = bpy.context.scene
scene.render.engine = 'BLENDER_WORKBENCH'
scene.render.resolution_x = 768
scene.render.resolution_y = 768
scene.render.film_transparent = True
scene.render.filepath = SHOT
scene.render.image_settings.file_format = 'PNG'
for o in bpy.data.objects: o.select_set(False)
if arm:
    a = arm[0]
    # pose left forearm if present for proof of skinning
    tgt = None
    for nm in a.pose.bones:
        if 'ForeArm' in nm.name and 'Left' in nm.name:
            tgt = nm; break
    if tgt:
        tgt.rotation_mode = 'XYZ'; tgt.rotation_euler[1] = 0.5
bpy.ops.render.render(write_still=True)
print("SHOT saved", SHOT, flush=True)
bpy.ops.wm.save_as_mainfile(filepath=OUT)
print("SAVED", OUT, flush=True)
