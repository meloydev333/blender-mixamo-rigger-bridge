# Blender Mixamo Rigger Bridge

One-click **Adobe Mixamo auto-rigger** for Blender 4.1+.

Select a mesh → **Rig Selected with Mixamo** → the bridge exports it, drives
Mixamo's auto-rigger in Chromium (Playwright, same idea as
[`v1xel/mixamo-mcp`](https://github.com/V1xel/mixamo-mcp)), auto-places the
chin / wrist / elbow / knee / groin markers with render-anchored detection +
closed-loop DOM verification, waits through rigging + review, downloads the
rigged FBX **with skin**, and imports it back into your scene.

## Layout

```
blender-mixamo-rigger-bridge/
  mixamo_rigger_bridge/   Blender addon (Blender 4.1+, panel: 3D View > Mixamo)
  bridge/                 pipeline: mixamo_pipeline.py, joints.py, pose_markers.py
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
   **Login to Mixamo (one-time)** and log in with Adobe in the opened browser.
5. Select a mesh → **Rig Selected with Mixamo**. Done.

## Notes

- Character should be an upright humanoid (T/A-pose works best), single mesh.
- Export faces +Z (Blender front view) with feet at Z=0; the bridge normalizes
  orientation (flips to +Z, drops to ground) automatically.
- Mixamo FBX downloads are centimeter-scale; the addon imports with
  `global_scale=100`.
- First login persists in `<work>/mixamo_profile`; headless mode works after that.
- Marker placement is automatic with DOM-verified closed loop; if verification
  fails it pauses and lets you nudge markers + click NEXT manually.

## Proof

Rigged with the real Mixamo auto-rigger via this pipeline (all verified in Blender 4.1):

| Character | Result | Bones |
|---|---|---|
| `test.obj` policeman | `rigged/test_mixamo_rigged.fbx` + `_bl41.blend` | 49 `mixamorig:` bones, skinned |
| Turbo Granny | `rigged/turbogranny_mixamo_rigged.fbx` + `_bl41.blend` | 65 bones, skinned |
| Alley Avenger (with cape) | `rigged/TheAlleyAvanger_mixamo_rigged.fbx` + `_bl41.blend` | 65 bones, skinned |

The Alley Avenger initially bounced back to the marker screen; the fix was the
degeneracy guard (adjacent markers kept >=45px apart so Mixamo raycasts them
onto distinct mesh points) plus unchecking Mixamo's mirror-symmetry (it mirrors
about the canvas center, which fights per-side computed targets).
