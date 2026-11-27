# Blender Mixamo Rigger Bridge

One-click **Adobe Mixamo auto-rigger** for Blender 4.1+.

Select a mesh → **Rig Selected with Mixamo** → the bridge exports it, opens
Mixamo's auto-rigger in a visible Chromium window where **you place the
markers and click NEXT**, then it waits through rigging + review, downloads
the rigged FBX **with skin**, and imports it back into your scene **with your
original materials**. Optional tickbox removes the original unrigged mesh.

## Layout

```
blender-mixamo-rigger-bridge/
  mixamo_rigger_bridge/   Blender addon (Blender 4.1+, panel: 3D View > Mixamo)
  bridge/                 pipeline: mixamo_pipeline.py, joints.py
  tools/                  install_bridge.bat, verify_fbx_41.py
  rigged/                 downloaded rigged FBX + .blend files (examples)
  dist/                   installable addon zip for other PCs
```

## Install (new PC)

1. Install Blender 4.1+, Python 3.10+, Git.
2. Run `tools/install_bridge.bat` (installs `bridge/requirements.txt` + Chromium).
3. Blender → Edit → Preferences → Add-ons → Install → pick
   `dist/mixamo_rigger_bridge.zip` → enable **Mixamo Rigger Bridge**.
4. In 3D View → sidebar **Mixamo**: set Work Folder + Python exe, then
   **Login to Mixamo (one-time)** and log in with Adobe in the opened browser
   (it closes itself after a few seconds).
5. Select a mesh → **Rig Selected with Mixamo** → place markers in the
   browser, click NEXT → done. The rigged mesh comes back with your materials;
   tick **Remove original mesh** to delete the unrigged copy.

## Notes

- Character should be an upright humanoid (T/A-pose works best), single mesh.
- Export faces +Z (Blender front view) with feet at Z=0; the bridge normalizes
  orientation (flips to +Z, drops to ground) automatically. Materials are
  skipped for the upload (Mixamo ignores them) and restored locally on import.
- Mixamo FBX downloads are centimeter-scale; the addon imports with
  `global_scale=100`.
- First login persists in `<work>/mixamo_profile`; the login browser closes
  itself so **Rig Selected** can run right away.
- If Mixamo rejects the markers ("place all markers on the character"), the
  pipeline stops fast with that message - fix the markers and just re-run.
- **Setup Arm/Leg IK** (select the rigged armature first): one-click IK with
  `IK.Hand` / `IK.Foot` handles and `IK.Pole.Elbow` / `IK.Pole.Knee` targets,
  pole angles auto-solved, `IK Controls` + `Mixamo Body` bone collections,
  sphere gizmos. Original materials are kept; `*_End` leaf bones are removed.

## Proof

Rigged with the real Mixamo auto-rigger via this pipeline (all verified in Blender 4.1):

| Character | Result | Bones |
|---|---|---|
| `test.obj` policeman | `rigged/test_mixamo_rigged.fbx` + `_bl41.blend` | 49 `mixamorig:` bones, skinned |
| Turbo Granny | `rigged/turbogranny_mixamo_rigged.fbx` + `_bl41.blend` | 65 bones, skinned |
| Alley Avenger (with cape) | `rigged/TheAlleyAvanger_mixamo_rigged.fbx` + `_bl41.blend` | 65 bones, skinned |
