"""Headless test of incremental geometry. Requires StreamlineBuilder running a time-independent
field such as examples\\lorenz.i on the given port.

    blender -b --factory-startup --python scripts/test_blender_delta.py -- [port]
"""

import importlib.util
import os
import sys

import bpy
import numpy as np

port = int(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else 48751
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
scene.render.fps = 1
scene.frame_start = 0
scene.frame_end = 60
settings = scene.streamline
settings.port = port
settings.mode = "GEOMETRY"

scene.cursor.location = (1.0, 1.0, 1.0)  # the seed is the object's location when it is created
bpy.ops.streamline.create_object()
obj = bpy.context.object
obj.streamline.integration_step_size = 0.01
obj.streamline.integration_steps = 5000
bpy.context.view_layer.update()


def blender_state():
    mesh = obj.data
    vertices = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", vertices)
    corners = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    return vertices, corners, len(mesh.polygons)


def fresh_mesh(frame):
    """The complete mesh at `frame`, fetched under a name the Builder has not seen a mesh for."""
    probe = addon.client.Client()
    try:
        name = f"Fresh{frame}"
        return probe.request(addon.client.SL_MODE_GEOMETRY, frame - scene.frame_start + settings.time_offset,
                             port, 120.0, name, tuple(obj["_streamline_seed"]),
                             obj.streamline.integration_step_size, obj.streamline.integration_steps)
    finally:
        probe.close()


def compare(frame):
    world_to_local = np.linalg.inv(np.asarray(obj.matrix_world, dtype=np.float64))
    expected = fresh_mesh(frame)
    vertices, corners, polygons = blender_state()
    local = (expected.positions @ world_to_local[:3, :3].T + world_to_local[:3, 3]).astype(np.float32)
    return (np.array_equal(vertices, local.ravel()) and np.array_equal(corners, expected.indices)
            and polygons == len(expected.indices) // 3)


sizes = []
for frame in (1, 2, 2, 4):
    scene.frame_set(frame)
    check(settings.status.startswith("OK"), f"frame {frame}: {settings.status}")
    sizes.append(len(obj.data.vertices))
    check(compare(frame), f"frame {frame}: extended mesh equals a fresh mesh")
check(sizes[0] < sizes[1] == sizes[2] < sizes[3], f"mesh grows only with time (vertices {sizes})")
check("(+" in settings.status or sizes[2] == sizes[1], "status reports the added vertices")

# The vertices are stored in object space, so a moved object cannot extend its mesh and replaces it.
obj.location = (5.0, 1.0, 2.0)
bpy.context.view_layer.update()
scene.frame_set(6)
check(settings.status.startswith("OK") and "(+" not in settings.status, f"moved object: {settings.status}")
check(compare(6), "frame 6: moved object equals a fresh mesh")
scene.frame_set(8)
check("(+" in settings.status and compare(8), "frame 8: moved object extends again")

# Rendering: each frame extends the mesh in the prerender step.
settings.mode = "DESIGN"
obj.location = (1.0, 1.0, 1.0)
scene.frame_set(1)
cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
scene.collection.objects.link(cam)
cam.location = (0, -80, 20)
cam.rotation_euler = (1.4, 0, 0)
scene.camera = cam
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = scene.render.resolution_y = 32
scene.render.filepath = os.path.join(bpy.app.tempdir, "frame_")
scene.frame_end = 4
seen = []


def on_render_pre(s, depsgraph=None):
    seen.append((s.frame_current, len(obj.evaluated_get(depsgraph or bpy.context.evaluated_depsgraph_get()).data.vertices)))


bpy.app.handlers.render_pre.append(on_render_pre)
bpy.ops.render.render(animation=True)
bpy.app.handlers.render_pre.remove(on_render_pre)
print("rendered frames (frame, vertices):", seen)
check(len(seen) == 5 and all(a[1] < b[1] for a, b in zip(seen, seen[1:])), "geometry grows from frame to frame")
check(len(obj.data.vertices) == 114, "back to the design sphere after rendering")

addon.unregister()
print("RESULT:", "FAILED" if check.failed else "ALL PASSED")
sys.exit(1 if check.failed else 0)
