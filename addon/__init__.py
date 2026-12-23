"""Streamline Plugin: pulls live geometry from StreamlineBuilder over a localhost TCP socket."""

import queue
import threading
import traceback

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
import numpy as np

from . import client, meshing

DEFAULT_PORT = 48750

# True between render_init and render_complete/render_cancel.
_rendering = False


def _effective_mode(settings):
    if settings.mode == "GEOMETRY" or (_rendering and settings.final_on_render):
        return client.SL_MODE_GEOMETRY
    return client.SL_MODE_DESIGN


def _scene_time(scene, settings):
    fps = scene.render.fps / scene.render.fps_base
    frame = scene.frame_current + scene.frame_subframe
    return (frame - scene.frame_start) / fps + settings.time_offset


def _streamline_objects(scene):
    return [obj for obj in scene.objects if obj.type == "MESH" and obj.streamline.enabled]


def _scene_collection(scene, name):
    pending = list(scene.collection.children)
    while pending:
        collection = pending.pop()
        if collection.name == name:
            return collection
        pending.extend(collection.children)
    return None


_collection_cache = {}


def _remove_owned_mesh(mesh, name):
    if mesh.users or mesh.get("_streamline_collection") != name:
        return
    materials = list(mesh.materials)
    bpy.data.meshes.remove(mesh)
    for material in materials:
        if material is not None and not material.users and material.get("_streamline_collection") == name:
            bpy.data.materials.remove(material)


def _refresh_collection(scene, settings):
    name = settings.collection_name.strip()
    collection = _scene_collection(scene, name)
    cached = _collection_cache.get(scene.as_pointer())
    if collection is not None and cached is not None and cached[:2] == (name, settings.port):
        managed = [obj for obj in collection.objects if obj.get("_streamline_collection") == name]
        existing_names = {obj.get("_streamline_collection_item") for obj in managed if obj.type == "MESH"}
        if len(managed) == len(cached[2]) and existing_names == set(cached[2]):
            return

    items = client.get_client().request_collection(name, settings.port, settings.timeout)
    if collection is None and bpy.data.collections.get(name) is not None:
        raise client.StreamlineError(f"Collection '{name}' exists outside this scene")

    existing = {}
    if collection is not None:
        for obj in collection.objects:
            if obj.get("_streamline_collection") != name:
                continue
            item_name = obj.get("_streamline_collection_item")
            if obj.type != "MESH" or not isinstance(item_name, str) or item_name in existing:
                raise client.StreamlineError(f"Collection '{name}' has invalid managed objects")
            existing[item_name] = obj

    meshes = []
    materials = {}
    try:
        for item in items:
            mesh = bpy.data.meshes.new(item.name)
            mesh["_streamline_collection"] = name
            meshes.append((item, mesh))
            meshing.apply_mesh(mesh, item.mesh)
            if item.material_name is not None:
                key = (item.material_name, item.material_values)
                if key not in materials:
                    material = bpy.data.materials.new(item.material_name)
                    material["_streamline_collection"] = name
                    materials[key] = material
                    material.use_nodes = True
                    shader = material.node_tree.nodes.get("Principled BSDF")
                    if shader is None:
                        raise client.StreamlineError("The material has no Principled BSDF shader")
                    shader.inputs["Base Color"].default_value = item.material_values[:4]
                    shader.inputs["Metallic"].default_value = item.material_values[4]
                    shader.inputs["Roughness"].default_value = item.material_values[5]
                    shader.inputs["Alpha"].default_value = item.material_values[3]
                    material.diffuse_color = item.material_values[:4]
                    material.metallic = item.material_values[4]
                    material.roughness = item.material_values[5]
                mesh.materials.append(materials[key])
    except Exception:
        for _, mesh in meshes:
            bpy.data.meshes.remove(mesh)
        for material in materials.values():
            bpy.data.materials.remove(material)
        raise

    if collection is None:
        collection = bpy.data.collections.new(name)
        scene.collection.children.link(collection)
    for item, mesh in meshes:
        obj = existing.pop(item.name, None)
        if obj is None:
            obj = bpy.data.objects.new(item.name, mesh)
            obj["_streamline_collection"] = name
            obj["_streamline_collection_item"] = item.name
            collection.objects.link(obj)
        else:
            old_mesh = obj.data
            obj.data = mesh
            _remove_owned_mesh(old_mesh, name)
    for obj in existing.values():
        old_mesh = obj.data
        collection.objects.unlink(obj)
        if not obj.users_collection:
            bpy.data.objects.remove(obj)
            _remove_owned_mesh(old_mesh, name)
    _collection_cache[scene.as_pointer()] = (name, settings.port, tuple(item.name for item in items))


def _create_object(context):
    mesh = bpy.data.meshes.new("Streamline")
    obj = bpy.data.objects.new("Streamline", mesh)
    obj.streamline.enabled = True
    obj.location = context.scene.cursor.location
    context.scene.collection.objects.link(obj)
    context.view_layer.update()
    for other in context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj
    return obj


# Blender renders in a job thread while the main thread draws the viewport. Writing to
# the scene or its meshes from the render thread races with the viewport and crashes
# Blender, so the render handlers hand the work to the main thread and wait for it.
_requests = queue.Queue()
_serving = False
_MAIN_THREAD_TIMEOUT = 60.0


def _on_main_thread(function):
    if threading.current_thread() is threading.main_thread():
        return function()
    done = threading.Event()
    box = []
    _requests.put((function, done, box))
    if not done.wait(_MAIN_THREAD_TIMEOUT) or not box:
        return False
    return box[0]


def _serve_requests():
    global _serving
    while True:
        try:
            function, done, box = _requests.get_nowait()
        except queue.Empty:
            return 0.05
        _serving = True
        try:
            box.append(function())
        except Exception:
            traceback.print_exc()
        finally:
            _serving = False
            done.set()


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def refresh(scene, report=None):
    """Request geometry for the scene's current time and write it into every streamline object."""
    def run():
        try:
            return _refresh(scene, report)
        finally:
            _redraw()  # the Connect/Disconnect button follows the connection state

    return _on_main_thread(run)


def _refresh(scene, report):
    settings = scene.streamline
    objects = _streamline_objects(scene)
    collection_name = settings.collection_name.strip()
    if not objects and not collection_name:
        return False
    if not _serving and bpy.app.is_job_running("RENDER"):
        if report:
            report({"WARNING"}, "A render is running")
        return False
    mode = _effective_mode(settings)
    time_seconds = _scene_time(scene, settings)

    errors = []
    vertices = triangles = dropped = added = 0
    if collection_name:
        try:
            _refresh_collection(scene, settings)
        except (client.StreamlineError, OSError, ValueError, RuntimeError) as error:
            errors.append(f"{collection_name}: {error}")
    for obj in objects:
        try:
            mesh, skipped = _refresh_object(obj, settings, mode, time_seconds)
        except (client.StreamlineError, OSError, np.linalg.LinAlgError) as error:
            errors.append(f"{obj.name}: {error}")
            continue
        vertices += mesh.total_vertices
        triangles += mesh.total_triangles
        added += len(mesh.positions)
        dropped += skipped
    for name in set(_geometry) - {obj.name for obj in objects}:
        del _geometry[name]

    if errors:
        settings.status = "Error: " + "; ".join(errors)
        if report:
            report({"ERROR"}, settings.status)
        return False

    if not objects:
        settings.status = f"OK: collection {collection_name}"
        return True
    kind = "geometry" if mode == client.SL_MODE_GEOMETRY else "design sphere"
    count = f"{len(objects)} streamlines, " if len(objects) > 1 else ""
    settings.status = f"OK: {count}{kind} at t={time_seconds:.2f}s, {vertices} vertices, {triangles} triangles"
    if mode == client.SL_MODE_GEOMETRY and added != vertices:
        settings.status += f" (+{added} vertices)"
    if dropped:
        settings.status += f" ({dropped} degenerate triangles skipped)"
    return True


# Object name -> (signature, meshing.Geometry) of the streamline geometry held in the Blender mesh.
# The signature changes when the held vertices no longer fit: another mesh, or a moved object
# (vertices are stored in object space, so a delta can only extend them under the same transform).
_geometry = {}


def _refresh_object(obj, settings, mode, time_seconds):
    if obj.get("_streamline_seed_name") != obj.name:
        obj["_streamline_seed_name"] = obj.name
        obj["_streamline_seed"] = tuple(obj.matrix_world.translation)
    world = np.asarray(obj.matrix_world, dtype=np.float64)
    streamline_client = client.get_client()

    geometry = None
    if mode == client.SL_MODE_GEOMETRY:
        signature = (world.tobytes(), obj.data.as_pointer())
        held = _geometry.get(obj.name)
        if (held is None or held[0] != signature
                or streamline_client.held_vertices(obj.name) != len(obj.data.vertices)):
            streamline_client.forget_mesh(obj.name)
            held = _geometry[obj.name] = (signature, meshing.Geometry())
        geometry = held[1]
    else:
        _geometry.pop(obj.name, None)

    try:
        mesh = streamline_client.request(mode, time_seconds, settings.port, settings.timeout,
                                         obj.name, obj["_streamline_seed"],
                                         obj.streamline.integration_step_size, obj.streamline.integration_steps)
        inverse = np.linalg.inv(world)
        mesh.positions = (mesh.positions @ inverse[:3, :3].T + inverse[:3, 3]).astype(np.float32)
        mesh.normals = mesh.normals @ world[:3, :3]
        lengths = np.linalg.norm(mesh.normals, axis=1)
        if np.any(lengths == 0):
            raise client.StreamlineError("Builder sent a zero-length normal")
        mesh.normals = (mesh.normals / lengths[:, None]).astype(np.float32)
        if np.linalg.det(world[:3, :3]) < 0:
            mesh.indices = mesh.indices.reshape(-1, 3)[:, [0, 2, 1]].ravel()
        return mesh, meshing.apply_mesh(obj.data, mesh, geometry)
    except BaseException:
        # The Builder believes we hold the last mesh it sent; make it send everything again.
        streamline_client.forget_mesh(obj.name)
        _geometry.pop(obj.name, None)
        raise


@persistent
def _on_frame_change(scene, depsgraph=None):
    # While rendering, _on_render_pre fetches the geometry for each frame instead.
    if scene.streamline.auto_update and not _rendering:
        refresh(scene)


@persistent
def _on_load(_):
    _collection_cache.clear()


def _scene_from_handler(arg):
    return arg if isinstance(arg, bpy.types.Scene) else bpy.context.scene


@persistent
def _on_render_init(arg=None, depsgraph=None):
    global _rendering
    _rendering = True


@persistent
def _on_render_pre(scene, depsgraph=None):
    # Runs once per rendered frame, after the render depsgraph was evaluated for
    # that frame. Changes made here are only seen by the renderer once the
    # depsgraph is evaluated again.
    if _rendering and refresh(scene) and depsgraph is not None:
        depsgraph.update()


@persistent
def _on_render_finished(arg=None, depsgraph=None):
    global _rendering
    if not _rendering:
        return
    _rendering = False
    scene = _scene_from_handler(arg)
    if scene.streamline.final_on_render:
        refresh(scene)  # back to the design sphere when in design mode


class StreamlineObjectSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(
        name="Streamline",
        description="Show a streamline from the Builder in this mesh object",
        default=False,
    )
    integration_step_size: FloatProperty(
        name="Integration Step Size",
        description="Signed integration step size; negative values integrate backwards",
        default=0.01,
        precision=6,
    )
    integration_steps: IntProperty(
        name="Integration Steps",
        description="Maximum number of integration steps",
        min=1,
        default=100,
    )


class StreamlineSettings(bpy.types.PropertyGroup):
    collection_name: StringProperty(
        name="Collection Name",
        description="Name of a static mesh collection in the Builder input (leave empty for none)",
        default="",
    )
    mode: EnumProperty(
        name="Mode",
        items=[
            ("DESIGN", "Design", "Show a sphere at the seed with the tube radius"),
            ("GEOMETRY", "Geometry", "Show the real geometry from the Builder"),
        ],
        default="DESIGN",
    )
    final_on_render: BoolProperty(
        name="Real Geometry When Rendering",
        description="Render the real geometry even while in Design mode",
        default=True,
    )
    auto_update: BoolProperty(
        name="Update On Frame Change",
        description="Request new geometry from the Builder whenever the frame changes, "
        "including before every frame of an animation render",
        default=True,
    )
    port: IntProperty(name="Port", min=1, max=65535, default=DEFAULT_PORT)
    timeout: FloatProperty(name="Timeout", description="Seconds to wait for the Builder", min=0.5, max=600.0, default=10.0)
    time_offset: FloatProperty(
        name="Time Offset",
        description="Seconds added to the time sent to the Builder (time 0 is the start frame)",
        default=0.0,
    )
    status: StringProperty(name="Status", default="Not connected")


class STREAMLINE_OT_update(bpy.types.Operator):
    bl_idname = "streamline.update"
    bl_label = "Update Now"
    bl_description = "Request geometry from the Builder for the current frame"

    def execute(self, context):
        _collection_cache.pop(context.scene.as_pointer(), None)
        if not _streamline_objects(context.scene) and not context.scene.streamline.collection_name.strip():
            _create_object(context)
        return {"FINISHED"} if refresh(context.scene, self.report) else {"CANCELLED"}


class STREAMLINE_OT_create_object(bpy.types.Operator):
    bl_idname = "streamline.create_object"
    bl_label = "Create Streamline Object"
    bl_description = "Create a mesh object that shows a streamline from the Builder"

    def execute(self, context):
        _create_object(context)
        refresh(context.scene)
        return {"FINISHED"}


class STREAMLINE_OT_connect(bpy.types.Operator):
    bl_idname = "streamline.connect"
    bl_label = "Connect"
    bl_description = "Open a new connection to the Builder"

    def execute(self, context):
        settings = context.scene.streamline
        try:
            client.get_client().connect(settings.port, settings.timeout)
        except (client.StreamlineError, OSError) as error:
            settings.status = f"Error: {error}"
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        settings.status = f"Connected to 127.0.0.1:{settings.port}"
        return {"FINISHED"}


class STREAMLINE_OT_disconnect(bpy.types.Operator):
    bl_idname = "streamline.disconnect"
    bl_label = "Disconnect"
    bl_description = "Close the connection to the Builder"

    def execute(self, context):
        client.get_client().disconnect()
        context.scene.streamline.status = "Disconnected"
        return {"FINISHED"}


class STREAMLINE_PT_panel(bpy.types.Panel):
    bl_label = "Streamline"
    bl_idname = "STREAMLINE_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Streamline"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.streamline

        layout.operator("streamline.create_object", icon="MESH_CUBE")
        layout.prop(settings, "collection_name")
        layout.prop(settings, "mode", expand=True)
        layout.prop(settings, "final_on_render")
        layout.prop(settings, "auto_update")

        col = layout.column(align=True)
        col.prop(settings, "port")
        col.prop(settings, "timeout")
        col.prop(settings, "time_offset")

        row = layout.row(align=True)
        row.operator("streamline.update", icon="FILE_REFRESH")
        if client.get_client().connected:
            row.operator("streamline.disconnect", icon="X")
        else:
            row.operator("streamline.connect", icon="LINKED")

        box = layout.box()
        box.label(text=settings.status, icon="ERROR" if settings.status.startswith("Error") else "INFO")


class STREAMLINE_PT_object_panel(bpy.types.Panel):
    bl_label = "Streamline"
    bl_idname = "STREAMLINE_PT_object_panel"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "object"

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == "MESH"

    def draw_header(self, context):
        self.layout.prop(context.object.streamline, "enabled", text="")

    def draw(self, context):
        settings = context.object.streamline
        layout = self.layout
        layout.use_property_split = True
        layout.active = settings.enabled
        layout.prop(settings, "integration_step_size", text="Step Size")
        layout.prop(settings, "integration_steps", text="Steps")


_classes = (
    StreamlineObjectSettings,
    StreamlineSettings,
    STREAMLINE_OT_update,
    STREAMLINE_OT_create_object,
    STREAMLINE_OT_connect,
    STREAMLINE_OT_disconnect,
    STREAMLINE_PT_panel,
    STREAMLINE_PT_object_panel,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.streamline = PointerProperty(type=StreamlineSettings)
    bpy.types.Object.streamline = PointerProperty(type=StreamlineObjectSettings)

    bpy.app.handlers.frame_change_pre.append(_on_frame_change)
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.timers.register(_serve_requests, persistent=True)
    bpy.app.handlers.render_init.append(_on_render_init)
    bpy.app.handlers.render_pre.append(_on_render_pre)
    bpy.app.handlers.render_complete.append(_on_render_finished)
    bpy.app.handlers.render_cancel.append(_on_render_finished)


def unregister():
    bpy.app.handlers.render_cancel.remove(_on_render_finished)
    bpy.app.handlers.render_complete.remove(_on_render_finished)
    bpy.app.handlers.render_pre.remove(_on_render_pre)
    bpy.app.handlers.render_init.remove(_on_render_init)
    bpy.app.handlers.frame_change_pre.remove(_on_frame_change)
    bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(_serve_requests):
        bpy.app.timers.unregister(_serve_requests)

    del bpy.types.Object.streamline
    del bpy.types.Scene.streamline
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    client.shutdown()
    _geometry.clear()
    _collection_cache.clear()
