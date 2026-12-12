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
settings.port = port
settings.mode = "GEOMETRY"
settings.auto_update = False
bpy.ops.streamline.create_object()
obj = bpy.context.object
assert obj.streamline.enabled
assert abs(obj.streamline.integration_step_size - 0.01) < 1e-6
assert obj.streamline.integration_steps == 100
assert settings.status.startswith("OK"), settings.status
assert tuple(obj["_streamline_seed"]) == (1, 0, 0), obj["_streamline_seed"]

settings.mode = "DESIGN"
assert addon.refresh(scene), settings.status
design = np.array([obj.matrix_world @ vertex.co for vertex in obj.data.vertices])
assert np.allclose(np.linalg.norm(design - (1, 0, 0), axis=1), 0.05, atol=1e-5), \
    "design mode did not build a sphere with the tube radius at the seed"
camera = bpy.data.objects.new("TestCamera", bpy.data.cameras.new("TestCamera"))
scene.collection.objects.link(camera)
camera.location = (1, 0, 10)
scene.camera = camera
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = scene.render.resolution_y = 32
rendered_vertices = []


def record_render(s, depsgraph=None):
    rendered_vertices.append(len(obj.data.vertices))


bpy.app.handlers.render_pre.append(record_render)
try:
    bpy.ops.render.render()
finally:
    bpy.app.handlers.render_pre.remove(record_render)
assert rendered_vertices and rendered_vertices[0] != len(design), "render did not use real streamline geometry"
assert len(obj.data.vertices) == len(design), "design sphere was not restored after rendering"
settings.mode = "GEOMETRY"
assert addon.refresh(scene), settings.status


def world_positions():
    return np.array([obj.matrix_world @ vertex.co for vertex in obj.data.vertices])


initial = world_positions()
assert len(initial) > 0
obj.streamline.integration_steps = 40
assert addon.refresh(scene), settings.status
short = world_positions()
assert initial[:, 2].max() > short[:, 2].max() + 0.4, "integration steps did not affect geometry"
obj.streamline.integration_step_size = 0.05
assert addon.refresh(scene), settings.status
initial = world_positions()
assert initial[:, 2].max() > short[:, 2].max() + 1.0, "integration step size did not affect geometry"
obj.streamline.integration_step_size = -0.05
assert addon.refresh(scene), settings.status
assert world_positions()[:, 2].min() < -1.0, "negative step size did not integrate backwards"
obj.streamline.integration_step_size = 0.0
assert not addon.refresh(scene) and settings.status.startswith("Error"), "zero step size was accepted"
obj.streamline.integration_step_size = 0.05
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
addon.client.get_client().disconnect()
assert not addon.client.get_client().connected
bpy.ops.streamline.connect()
assert addon.client.get_client().connected, settings.status
assert addon.refresh(scene), settings.status
assert np.allclose(world_positions(), timed, atol=1e-4), "reconnection lost the seed"
settings.port = port + 1
try:
    bpy.ops.streamline.connect()
    raise AssertionError("connecting to a dead port succeeded")
except RuntimeError:
    assert settings.status.startswith("Error"), settings.status
assert not addon.client.get_client().connected
settings.port = port
assert addon.refresh(scene), "Update Now did not reconnect: " + settings.status
assert addon.client.get_client().connected

obj.name = "RenamedStreamline"
assert addon.refresh(scene), settings.status
assert tuple(obj["_streamline_seed"]) == (5, -2, 1), obj["_streamline_seed"]
renamed = world_positions()
assert renamed.shape != timed.shape or not np.allclose(renamed, timed, atol=1e-4), \
    "rename did not create a new streamline"

# Two streamline objects with opposite step sizes are refreshed independently.
obj.location = (1, 0, 0)
obj.rotation_euler = (0, 0, 0)
obj.scale = (1, 1, 1)
obj.name = "Forward"
obj.streamline.integration_step_size = 0.05
bpy.context.view_layer.update()
bpy.ops.streamline.create_object()
backward = bpy.context.object
assert backward != obj and backward.streamline.enabled
backward.name = "Backward"
backward.streamline.integration_step_size = -0.05
assert addon.refresh(scene), settings.status
assert settings.status.startswith("OK: 2 streamlines"), settings.status
forward_z = np.array([(obj.matrix_world @ v.co).z for v in obj.data.vertices])
backward_z = np.array([(backward.matrix_world @ v.co).z for v in backward.data.vertices])
assert forward_z.min() > -0.5 and forward_z.max() > 1.0, "positive object did not integrate forwards"
assert backward_z.max() < 0.5 and backward_z.min() < -1.0, "negative object did not integrate backwards"

addon.unregister()
print("Streamline integration test passed")
