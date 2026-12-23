"""Blender integration test for a Builder running with examples/Horns.i."""

import importlib.util
import os
import sys
import tempfile

import bpy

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
scene.streamline.port = port
scene.streamline.collection_name = "Horn Collection"
scene.streamline.auto_update = False

collection = bpy.data.collections.new("Horn Collection")
scene.collection.children.link(collection)
unmanaged = bpy.data.objects.new("Keep me", None)
collection.objects.link(unmanaged)

assert bpy.ops.streamline.update() == {"FINISHED"}, scene.streamline.status
objects = {obj.get("_streamline_collection_item"): obj for obj in collection.objects
           if obj.get("_streamline_collection") == "Horn Collection"}
assert len(objects) == 14, len(objects)
assert collection.objects.get("Keep me") == unmanaged
assert not addon._streamline_objects(scene)
assert set(objects) == {*(f"mesh{i}" for i in range(1, 11)),
                        *(f"meshs{i}" for i in range(1, 5))}
for name, obj in objects.items():
    assert len(obj.data.vertices) == 10368, name
    assert len(obj.data.polygons) > 20000, name
    assert len(obj.data.materials) == 1, name
    material = obj.data.materials[0]
    color = (0.2, 0.8, 0.2, 1.0) if name.startswith("meshs") else (0.8, 0.2, 0.2, 1.0)
    assert all(abs(a - b) < 1e-5 for a, b in zip(material.diffuse_color, color)), name
    assert abs(material.metallic) < 1e-5 and abs(material.roughness - 0.5) < 1e-5

assert addon.refresh(scene), scene.streamline.status
assert len(collection.objects) == 15
assert bpy.ops.streamline.update() == {"FINISHED"}, scene.streamline.status
assert len(collection.objects) == 15
assert collection.objects.get("Keep me") == unmanaged
assert len([material for material in bpy.data.materials
            if material.get("_streamline_collection") == "Horn Collection"]) == 2

with tempfile.TemporaryDirectory() as directory:
    scene_path = os.path.join(directory, "collection.blend")
    bpy.ops.wm.save_as_mainfile(filepath=scene_path)
    bpy.ops.wm.open_mainfile(filepath=scene_path)
    scene = bpy.context.scene
    assert scene.streamline.collection_name == "Horn Collection"
    assert addon.refresh(scene), scene.streamline.status
    collection = bpy.data.collections["Horn Collection"]
    assert len(collection.objects) == 15

for obj in list(collection.objects):
    if obj.get("_streamline_collection") == "Horn Collection":
        collection.objects.unlink(obj)
addon._collection_cache.clear()
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = scene.render.resolution_y = 32
seen = []


def record_render(current_scene, depsgraph=None):
    seen.append(sum(obj.get("_streamline_collection") == "Horn Collection"
                    for obj in bpy.data.collections["Horn Collection"].objects))


bpy.app.handlers.render_pre.append(record_render)
try:
    bpy.ops.render.render()
finally:
    bpy.app.handlers.render_pre.remove(record_render)
assert seen == [14], seen

scene.streamline.collection_name = "Missing Collection"
assert not addon.refresh(scene)
assert "not found" in scene.streamline.status, scene.streamline.status
assert len(collection.objects) == 15

addon.unregister()
print("Static collection integration test passed")
