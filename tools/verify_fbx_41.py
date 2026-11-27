import bpy, os, sys
FBX = r"C:\Users\Csabi\Desktop\Addons\blender-mixamo-rigger-bridge\rigged\test_mixamo_rigged.fbx"
OUT = r"C:\Users\Csabi\Desktop\Addons\blender-mixamo-rigger-bridge\rigged\test_mixamo_rigged_bl41.blend"
SHOT = r"C:\Users\Csabi\Desktop\Addons\blender-mixamo-rigger-bridge\rigged\test_mixamo_proof.png"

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
    print("BONES:", [b.name for b in arm[0].data.bones][:70], flush=True)

# proof render: slight arm pose + front camera
bpy.ops.object.camera_add(location=(0, -4.2, 1.4), rotation=(1.32, 0, 0))
bpy.context.scene.camera = bpy.context.view_layer.objects.active
bpy.ops.object.light_add(type='SUN', location=(2, -3, 4))
scene = bpy.context.scene
scene.render.engine = 'BLENDER_WORKBENCH'
scene.render.resolution_x = 768
scene.render.resolution_y = 768
scene.render.film_transparent = True
scene.render.filepath = SHOT
scene.render.image_settings.file_settings.file_format if False else None
scene.render.image_settings.file_format = 'PNG'
for o in bpy.data.objects: o.select_set(False)
if arm:
    a = arm[0]
    bpy.context.view_layer.objects.active = a
    bpy.ops.object.mode_set(mode='POSE')
    for bn in ("mixamorig:LeftForeArm", "mixamorig:LeftArm", "LeftForeArm"):
        if bn in a.pose.bones:
            a.pose.bones[bn].rotation_mode = 'XYZ'
            a.pose.bones[bn].rotation_euler[1] = 0.5
            break
    bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.render.render(write_still=True)
print("SHOT saved", SHOT, flush=True)
bpy.ops.wm.save_as_mainfile(filepath=OUT)
print("SAVED", OUT, flush=True)
