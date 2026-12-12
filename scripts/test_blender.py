"""Headless integration test. Requires StreamlineBuilder running on the given port.

    blender -b --factory-startup --python scripts/test_blender.py -- [port]
"""

import importlib.util
import os
import sys
import tempfile

import bpy

port = int(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else 48750
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

spec = importlib.util.spec_from_file_location(
    "streamline_plugin", os.path.join(root, "addon", "__init__.py"),
    submodule_search_locations=[os.path.join(root, "addon")])
addon = importlib.util.module_from_spec(spec)
sys.modules["streamline_plugin"] = addon
spec.loader.exec_module(addon)
addon.register()


def check(condition, message):
    print(("PASS " if condition else "FAIL ") + message)
    if not condition:
        check.failed = True


check.failed = False

scene = bpy.context.scene
scene.render.fps = 1  # one frame == one second, so radius = 1 + 0.15 * frame_offset
scene.frame_start = 1
scene.frame_end = 3
settings = scene.streamline
settings.port = port

# Design mode: a sphere with the reported bounds at t=0.
bpy.ops.streamline.create_object()
obj = bpy.context.object
print(settings.status)
check(len(obj.data.vertices) == 114 and len(obj.data.polygons) == 224, "design mode builds a sphere")
check(abs(obj.dimensions.x - 2.0) < 1e-4, f"design sphere is 2 wide at t=0 (got {obj.dimensions.x})")

# Shading assigned in design mode must survive the switch to real geometry.
material = bpy.data.materials.new("TestShading")
obj.data.materials.append(material)

scene.frame_set(31)  # t = 30 s -> radius 5.5
check(abs(obj.dimensions.x - 11.0) < 1e-4, f"frame change updates the design sphere (got {obj.dimensions.x})")

settings.mode = "GEOMETRY"
bpy.ops.streamline.update()
print(settings.status)
check(len(obj.data.vertices) == 2145 and len(obj.data.polygons) == 3968, "geometry mode builds the sphere")
check(abs(obj.dimensions.x - 11.0) < 0.05, f"sphere diameter at t=30 (got {obj.dimensions.x})")
check(obj.data.materials[0] == material, "material survives geometry swap")
normals = obj.data.corner_normals
sample = [(c.vector, obj.data.vertices[obj.data.loops[i].vertex_index].co.normalized()) for i, c in enumerate(normals) if i % 997 == 0]
check(all((n - p).length < 1e-3 for n, p in sample), "custom normals are radial")

# Animation render from design mode: each frame must use the real geometry for its own time.
settings.mode = "DESIGN"
scene.frame_set(1)
cam_data = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam)
cam.location = (0, -40, 0)
cam.rotation_euler = (1.5708, 0, 0)
scene.camera = cam
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = scene.render.resolution_y = 64
scene.render.filepath = os.path.join(tempfile.mkdtemp(), "frame_")

seen = []


def on_render_pre(s, depsgraph=None):
    evaluated = obj.evaluated_get(depsgraph or bpy.context.evaluated_depsgraph_get())
    seen.append((s.frame_current, len(evaluated.data.vertices), round(evaluated.dimensions.x, 2)))


bpy.app.handlers.render_pre.append(on_render_pre)
bpy.ops.render.render(animation=True)
bpy.app.handlers.render_pre.remove(on_render_pre)
print("rendered frames (frame, vertices, diameter):", seen)
check(len(seen) == 3, "three frames rendered")
check(all(v == 2145 for _, v, _ in seen), "real geometry used while rendering")
check([d for _, _, d in seen] == sorted(set(d for _, _, d in seen)) and len(set(d for _, _, d in seen)) == 3,
      "geometry grows from frame to frame")
check(len(obj.data.vertices) == 114, "back to the design sphere after rendering")

# Builder gone: errors are reported, not raised.
settings.port = port + 1
try:
    bpy.ops.streamline.update()
    check(False, "unreachable Builder reports an error")
except RuntimeError:
    check(True, "unreachable Builder reports an error")
print(settings.status)
check(settings.status.startswith("Error"), "status shows the error")

addon.unregister()
print("RESULT:", "FAILED" if check.failed else "ALL PASSED")
sys.exit(1 if check.failed else 0)
