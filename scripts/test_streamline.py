"""Blender integration test for a builder running with tests\\time-field.i."""

import importlib.util
import os
import sys

import bpy
import numpy as np

port = int(sys.argv[sys.argv.index("--") + 1])
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "streamline_plugin", os.path.join(root, "addon", "__init__.py"),
    submodule_search_locations=[os.path.join(root, "addon")])
addon = importlib.util.module_from_spec(spec)
sys.modules["streamline_plugin"] = addon
spec.loader.exec_module(addon)
addon.register()

scene = bpy.context.scene
scene.cursor.location = (1, 0, 0)
scene.render.fps = 1
scene.frame_start = 1
settings = scene.streamline
assert abs(settings.integration_step_size - 0.01) < 1e-6
assert settings.integration_steps == 100
settings.port = port
settings.mode = "GEOMETRY"
settings.auto_update = False
bpy.ops.streamline.create_object()
obj = settings.target
assert settings.status.startswith("OK"), settings.status
assert tuple(obj["_streamline_seed"]) == (1, 0, 0), obj["_streamline_seed"]


def world_positions():
    return np.array([obj.matrix_world @ vertex.co for vertex in obj.data.vertices])


initial = world_positions()
assert len(initial) > 0
settings.integration_steps = 40
assert addon.refresh(scene), settings.status
short = world_positions()
assert initial[:, 2].max() > short[:, 2].max() + 0.4, "integration steps did not affect geometry"
settings.integration_step_size = 0.05
assert addon.refresh(scene), settings.status
initial = world_positions()
assert initial[:, 2].max() > short[:, 2].max() + 1.0, "integration step size did not affect geometry"
settings.integration_step_size = -0.05
assert addon.refresh(scene), settings.status
assert world_positions()[:, 2].min() < -1.0, "negative step size did not integrate backwards"
settings.integration_step_size = 0.0
assert not addon.refresh(scene) and settings.status.startswith("Error"), "zero step size was accepted"
settings.integration_step_size = 0.05
assert addon.refresh(scene), settings.status
for polygon in obj.data.polygons[:100]:
    indices = polygon.vertices
    a, b, c = (obj.data.vertices[i].co for i in indices)
    normal = obj.data.corner_normals[polygon.loop_start].vector
    assert (b - a).cross(c - a).dot(normal) > 0, "triangle winding disagrees with vertex normals"
scene.frame_set(2)
assert addon.refresh(scene), settings.status
timed = world_positions()
assert timed[:, 2].max() > initial[:, 2].max() + 1.0, "time did not affect the vector field"

obj.location = (5, -2, 1)
obj.rotation_euler = (0.2, 0.3, 0.4)
obj.scale = (2, 0.5, 1.5)
bpy.context.view_layer.update()
assert addon.refresh(scene), settings.status
assert np.allclose(world_positions(), timed, atol=1e-4), "object transform moved the world-space streamline"
obj.scale.x = -2
bpy.context.view_layer.update()
assert addon.refresh(scene), settings.status
assert np.allclose(world_positions(), timed, atol=1e-4), "negative scale moved the world-space streamline"
for polygon in obj.data.polygons[:100]:
    a, b, c = (obj.data.vertices[i].co for i in polygon.vertices)
    normal = obj.data.corner_normals[polygon.loop_start].vector
    assert (b - a).cross(c - a).dot(normal) > 0, "negative scale reversed the triangle winding"
addon.native.get_client().disconnect()
assert addon.refresh(scene), settings.status
assert np.allclose(world_positions(), timed, atol=1e-4), "reconnection lost the seed"

obj.name = "RenamedStreamline"
assert addon.refresh(scene), settings.status
assert tuple(obj["_streamline_seed"]) == (5, -2, 1), obj["_streamline_seed"]
renamed = world_positions()
assert renamed.shape != timed.shape or not np.allclose(renamed, timed, atol=1e-4), \
    "rename did not create a new streamline"

addon.unregister()
print("Streamline integration test passed")
