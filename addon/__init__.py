"""Streamline Plugin: pulls live geometry from StreamlineBuilder over a localhost TCP socket."""

import queue
import threading
import traceback

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
import numpy as np

from . import meshing, native

DEFAULT_PORT = 48750

# True between render_init and render_complete/render_cancel.
_rendering = False


def _effective_mode(settings):
    if settings.mode == "GEOMETRY" or (_rendering and settings.final_on_render):
        return native.SL_MODE_GEOMETRY
    return native.SL_MODE_DESIGN


def _scene_time(scene, settings):
    fps = scene.render.fps / scene.render.fps_base
    frame = scene.frame_current + scene.frame_subframe
    return (frame - scene.frame_start) / fps + settings.time_offset


def _ensure_target(context):
    settings = context.scene.streamline
    if settings.target and settings.target.type == "MESH":
        return settings.target
    mesh = bpy.data.meshes.new("Streamline")
    obj = bpy.data.objects.new("Streamline", mesh)
    obj.location = context.scene.cursor.location
    context.scene.collection.objects.link(obj)
    context.view_layer.update()
    settings.target = obj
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


def refresh(scene, report=None):
    """Request geometry for the scene's current time and write it into the target object."""
    return _on_main_thread(lambda: _refresh(scene, report))


def _refresh(scene, report):
    settings = scene.streamline
    obj = settings.target
    if obj is None or obj.type != "MESH":
        return False
    if not _serving and bpy.app.is_job_running("RENDER"):
        if report:
            report({"WARNING"}, "A render is running")
        return False
    mode = _effective_mode(settings)
    time_seconds = _scene_time(scene, settings)
    try:
        if obj.get("_streamline_seed_name") != obj.name:
            obj["_streamline_seed_name"] = obj.name
            obj["_streamline_seed"] = tuple(obj.matrix_world.translation)
        mesh = native.get_client().request(mode, time_seconds, settings.port, settings.timeout,
                                           obj.name, obj["_streamline_seed"],
                                           settings.integration_step_size, settings.integration_steps)
        world = np.asarray(obj.matrix_world, dtype=np.float64)
        inverse = np.linalg.inv(world)
        mesh.positions = (mesh.positions @ inverse[:3, :3].T + inverse[:3, 3]).astype(np.float32)
        mesh.normals = mesh.normals @ world[:3, :3]
        lengths = np.linalg.norm(mesh.normals, axis=1)
        if np.any(lengths == 0):
            raise native.StreamlineError("Builder sent a zero-length normal")
        mesh.normals = (mesh.normals / lengths[:, None]).astype(np.float32)
        if np.linalg.det(world[:3, :3]) < 0:
            mesh.indices = mesh.indices.reshape(-1, 3)[:, [0, 2, 1]].ravel()
        dropped = meshing.apply_mesh(obj.data, mesh)
    except (native.StreamlineError, OSError, np.linalg.LinAlgError) as error:
        settings.status = f"Error: {error}"
        if report:
            report({"ERROR"}, str(error))
        return False

    kind = "geometry" if mode == native.SL_MODE_GEOMETRY else "design box"
    settings.status = f"OK: {kind} at t={time_seconds:.2f}s, {len(mesh.positions)} vertices, {len(mesh.indices) // 3} triangles"
    if dropped:
        settings.status += f" ({dropped} degenerate triangles skipped)"
    return True


@persistent
def _on_frame_change(scene, depsgraph=None):
    # While rendering, _on_render_pre fetches the geometry for each frame instead.
    if scene.streamline.auto_update and not _rendering:
        refresh(scene)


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
        refresh(scene)  # back to the design box when in design mode


class StreamlineSettings(bpy.types.PropertyGroup):
    target: PointerProperty(
        name="Object",
        description="Mesh object that receives the geometry",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == "MESH",
    )
    mode: EnumProperty(
        name="Mode",
        items=[
            ("DESIGN", "Design", "Show a box with the outer dimensions so shading can be set up"),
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
    status: StringProperty(name="Status", default="Not connected")


class STREAMLINE_OT_update(bpy.types.Operator):
    bl_idname = "streamline.update"
    bl_label = "Update Now"
    bl_description = "Request geometry from the Builder for the current frame"

    def execute(self, context):
        _ensure_target(context)
        return {"FINISHED"} if refresh(context.scene, self.report) else {"CANCELLED"}


class STREAMLINE_OT_create_object(bpy.types.Operator):
    bl_idname = "streamline.create_object"
    bl_label = "Create Streamline Object"
    bl_description = "Create the mesh object that shows the Builder geometry"

    def execute(self, context):
        _ensure_target(context)
        refresh(context.scene)
        return {"FINISHED"}


class STREAMLINE_OT_disconnect(bpy.types.Operator):
    bl_idname = "streamline.disconnect"
    bl_label = "Disconnect"
    bl_description = "Close the connection to the Builder"

    def execute(self, context):
        native.get_client().disconnect()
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

        if settings.target is None:
            layout.operator("streamline.create_object", icon="MESH_CUBE")
        else:
            layout.prop(settings, "target")
        layout.prop(settings, "mode", expand=True)
        layout.prop(settings, "final_on_render")
        layout.prop(settings, "auto_update")

        col = layout.column(align=True)
        col.prop(settings, "port")
        col.prop(settings, "timeout")
        col.prop(settings, "time_offset")
        col.prop(settings, "integration_step_size")
        col.prop(settings, "integration_steps")

        row = layout.row(align=True)
        row.operator("streamline.update", icon="FILE_REFRESH")
        row.operator("streamline.disconnect", icon="X")

        box = layout.box()
        box.label(text=settings.status, icon="ERROR" if settings.status.startswith("Error") else "INFO")


_classes = (
    StreamlineSettings,
    STREAMLINE_OT_update,
    STREAMLINE_OT_create_object,
    STREAMLINE_OT_disconnect,
    STREAMLINE_PT_panel,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.streamline = PointerProperty(type=StreamlineSettings)

    bpy.app.handlers.frame_change_pre.append(_on_frame_change)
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
    if bpy.app.timers.is_registered(_serve_requests):
        bpy.app.timers.unregister(_serve_requests)

    del bpy.types.Scene.streamline
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    native.shutdown()
