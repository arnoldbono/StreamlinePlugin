"""Renders a 1 minute Ultra HD animation of the Lorenz streamline.

    blender -b --factory-startup --python-exit-code 1 --python scripts/render_lorenz.py -- [options]

Start StreamlineBuilder first, using the Lorenz input file:

    dotnet run --project BoonOrg.StreamlineBuilder.csproj -- --file examples\\lorenz.i --port 48750

Scene: the streamline starts at (1, 1, 1) and is integrated for 5000 steps of 0.01 (the Builder scales the step
count with the time). Two spot lights illuminate it. The camera follows a circle around the centre of the final
geometry and always looks at that centre. The distance and the lens are derived from the final geometry, so the
attractor fills --fill of the frame height. Frame f is rendered for Builder time (f - 1) / fps seconds.

Options (after the "--"):
    --port N            Builder port (default 48750)
    --output PATH       output file without extension (default //render/lorenz, next to the .blend or the cwd)
    --fps N             frames per second (default 24)
    --duration S        animation length in seconds (default 60)
    --radius M          radius of the camera circle in metres (default 2.2 x the radius of the geometry)
    --height M          height of the camera circle above the centre (default 0.9 x the radius of the geometry)
    --lens MM           camera focal length (default: computed from --fill)
    --fill F            fraction of the frame height the geometry fills (default 0.85)
    --engine NAME       EEVEE (default), CYCLES or WORKBENCH
    --png               write a PNG per frame instead of one MP4 video
    --scale PERCENT     resolution percentage, e.g. 25 for a quick preview (default 100 = 3840 x 2160)
    --still FRAME       render only this frame to <output>.png
    --first F --last L  render only frames F to L (each at its own time); combine with --png
    --samples N         Cycles samples per pixel (default 64); Cycles renders on the GPU when there is one
"""

import argparse
import importlib.util
import math
import os
import sys

import bpy # type: ignore
import numpy as np
from mathutils import Vector # type: ignore

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SEED = (1.0, 1.0, 1.0)
STEP_SIZE = 0.01
STEPS = 5000
WIDTH, HEIGHT = 3840, 2160
SENSOR_WIDTH = 36.0


def parse_arguments():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Render the Lorenz streamline animation.")
    parser.add_argument("--port", type=int, default=48750)
    parser.add_argument("--output", default=os.path.join(os.getcwd(), "render", "lorenz"))
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--duration", type=float, default=60.0)
    parser.add_argument("--radius", type=float)
    parser.add_argument("--height", type=float)
    parser.add_argument("--lens", type=float)
    parser.add_argument("--fill", type=float, default=0.85)
    parser.add_argument("--engine", choices=("CYCLES", "EEVEE", "WORKBENCH"), default="EEVEE")
    parser.add_argument("--png", action="store_true")
    parser.add_argument("--scale", type=int, default=100)
    parser.add_argument("--still", type=int)
    parser.add_argument("--first", type=int)
    parser.add_argument("--last", type=int)
    parser.add_argument("--samples", type=int, default=64)
    return parser.parse_args(argv)


def load_addon():
    spec = importlib.util.spec_from_file_location(
        "streamline_plugin", os.path.join(ROOT, "addon", "__init__.py"),
        submodule_search_locations=[os.path.join(ROOT, "addon")])
    addon = importlib.util.module_from_spec(spec)
    sys.modules["streamline_plugin"] = addon
    spec.loader.exec_module(addon)
    addon.register()
    return addon


def link(scene, obj):
    scene.collection.objects.link(obj)
    return obj


def configure_render(scene, args):
    render = scene.render
    render.resolution_x, render.resolution_y = WIDTH, HEIGHT
    render.resolution_percentage = args.scale
    render.fps, render.fps_base = args.fps, 1.0
    scene.frame_start = 1
    scene.frame_end = max(1, round(args.duration * args.fps))  # 1 minute at 24 fps = frames 1..1440

    engines = {"EEVEE": ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"), "CYCLES": ("CYCLES",),
               "WORKBENCH": ("BLENDER_WORKBENCH",)}
    for engine in engines[args.engine]:
        try:
            render.engine = engine
            break
        except TypeError:
            continue
    if args.engine == "CYCLES":
        scene.cycles.samples = args.samples
        scene.cycles.use_denoising = True
        enable_gpu(scene)

    render.filepath = args.output
    settings = render.image_settings
    if args.still is not None or args.png:
        settings.file_format = "PNG"
        settings.color_mode = "RGB"
        if args.still is None:
            render.filepath = args.output + "_"
            render.use_overwrite = False  # a restarted run continues after the last frame on disk
        return
    if hasattr(settings, "media_type"):  # Blender 5: still images and video are separate media types
        settings.media_type = "VIDEO"
    settings.file_format = "FFMPEG"
    render.ffmpeg.format = "MPEG4"
    render.ffmpeg.codec = "H264"
    render.ffmpeg.constant_rate_factor = "HIGH"
    render.ffmpeg.ffmpeg_preset = "GOOD"


def enable_gpu(scene):
    """Render Cycles on all GPUs, preferring OptiX, and fall back to the CPU when there is none."""
    preferences = bpy.context.preferences.addons["cycles"].preferences
    for device_type in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
        try:
            preferences.compute_device_type = device_type
        except TypeError:
            continue
        preferences.refresh_devices()
        gpus = [device for device in preferences.devices if device.type != "CPU"]
        if gpus:
            for device in preferences.devices:
                device.use = device.type != "CPU"
            scene.cycles.device = "GPU"
            print(f"Cycles GPU rendering with {device_type}: {', '.join(device.name for device in gpus)}")
            return
    print("No GPU found for Cycles; rendering on the CPU")


def make_world(scene):
    world = bpy.data.worlds.new("Dark")
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.2, 0.22, 0.27, 1.0)  # metal needs something to reflect
    background.inputs["Strength"].default_value = 1.0
    scene.world = world


def make_streamline(scene, addon):
    mesh = bpy.data.meshes.new("Lorenz")
    obj = link(scene, bpy.data.objects.new("Lorenz", mesh))
    obj.location = SEED  # the Builder takes the object origin as the seed
    bpy.context.view_layer.update()  # make matrix_world current before the seed is read
    obj.streamline.enabled = True
    obj.streamline.integration_step_size = STEP_SIZE
    obj.streamline.integration_steps = STEPS

    material = bpy.data.materials.new("Streamline")
    material.use_nodes = True
    shader = material.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (0.8, 0.02, 0.015, 1.0)
    shader.inputs["Metallic"].default_value = 1.0
    shader.inputs["Roughness"].default_value = 0.3
    mesh.materials.append(material)

    settings = scene.streamline
    settings.mode = "GEOMETRY"
    if not addon.refresh(scene):
        sys.exit(f"Could not fetch the streamline: {settings.status}")
    print(settings.status)
    return obj


def bounding_sphere(obj):
    """Centre of the bounding box of the world-space vertices and the largest distance to it."""
    count = len(obj.data.vertices)
    local = np.empty(count * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", local)
    world = np.asarray(obj.matrix_world, dtype=np.float64)
    points = local.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    centre = (points.min(axis=0) + points.max(axis=0)) / 2
    return Vector(centre), float(np.linalg.norm(points - centre, axis=1).max()), points


def aim_at(obj, target):
    constraint = obj.constraints.new("TRACK_TO")
    constraint.target = target
    constraint.track_axis = "TRACK_NEGATIVE_Z"  # lights and cameras look along -Z
    constraint.up_axis = "UP_Y"


def make_lights(scene, centre, radius):
    target = link(scene, bpy.data.objects.new("LightTarget", None))
    target.location = centre
    distance = 2.5 * max(radius, 1.0)
    # Spot lights do not focus their power, so scale it with the square of the distance.
    power = 2500.0 * (distance / 5.0) ** 2
    cone = 2.0 * math.atan(3.0 * radius / distance)  # wide enough to light the floor around the curve
    placements = (
        ("KeyLight", (0.5, -0.5, 1.2), (1.0, 0.9, 0.8)),
        ("FillLight", (-0.8, 0.6, 0.5), (0.6, 0.75, 1.0)),
    )
    for name, direction, colour in placements:
        light = bpy.data.lights.new(name, "SPOT")
        light.energy = power
        light.color = colour
        light.spot_size = min(cone, math.radians(170.0))
        light.spot_blend = 0.5
        light.shadow_soft_size = 0.4
        obj = link(scene, bpy.data.objects.new(name, light))
        obj.location = centre + Vector(direction).normalized() * distance
        aim_at(obj, target)


def make_floor(scene, points, centre, radius):
    """A large plane just below the geometry, so the shadows of the streamline are visible from every side."""
    bpy.ops.mesh.primitive_plane_add(size=150.0 * radius, location=(centre.x, centre.y, float(points[:, 2].min()) - 0.05 * radius))
    floor = bpy.context.object
    floor.name = "Floor"
    material = bpy.data.materials.new("Floor")
    material.use_nodes = True
    shader = material.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (0.12, 0.125, 0.14, 1.0)
    shader.inputs["Roughness"].default_value = 0.7
    floor.data.materials.append(material)


def make_camera(scene, args, centre, radius, points):
    origin = link(scene, bpy.data.objects.new("Origin", None))
    origin.location = centre

    circle = args.radius if args.radius is not None else 2.2 * radius
    height = args.height if args.height is not None else 0.9 * radius
    bpy.ops.curve.primitive_bezier_circle_add(radius=circle, location=(centre.x, centre.y, centre.z + height))
    path = bpy.context.object
    path.name = "CameraPath"

    if args.lens is not None:
        lens = args.lens
    else:
        # The tangent of the vertical half field of view that keeps every point inside the frame, seen from
        # any position on the camera circle, with 1/fill as margin. The vertical sensor size follows from
        # the frame's aspect ratio, the camera's up direction is world Z.
        sample = points[::max(1, len(points) // 100_000)] - np.array(centre)
        needed = 0.0
        for angle in np.linspace(0.0, 2.0 * math.pi, 48, endpoint=False):
            eye = np.array([circle * math.cos(angle), circle * math.sin(angle), height])
            view = -eye / np.linalg.norm(eye)
            right = np.cross(view, (0.0, 0.0, 1.0))
            right /= np.linalg.norm(right)
            up = np.cross(right, view)
            to_points = sample - eye
            depth = to_points @ view
            extent = np.maximum(np.abs(to_points @ up), np.abs(to_points @ right) * HEIGHT / WIDTH)
            needed = max(needed, float((extent / depth).max()))
        lens = (SENSOR_WIDTH * HEIGHT / WIDTH / 2) / (needed / args.fill)
    print(f"Camera: radius {circle:.1f} m, height {height:.1f} m, lens {lens:.1f} mm")

    camera_data = bpy.data.cameras.new("Camera")
    camera_data.lens = lens
    camera_data.clip_end = 100.0 * radius
    camera = link(scene, bpy.data.objects.new("Camera", camera_data))
    scene.camera = camera

    follow = camera.constraints.new("FOLLOW_PATH")
    follow.target = path
    follow.use_fixed_location = True
    aim_at(camera, origin)

    # Constant speed around the circle from the first to the last frame.
    preferences = bpy.context.preferences.edit
    previous = preferences.keyframe_new_interpolation_type
    preferences.keyframe_new_interpolation_type = "LINEAR"
    try:
        follow.offset_factor = 0.0
        follow.keyframe_insert("offset_factor", frame=scene.frame_start)
        follow.offset_factor = 1.0
        follow.keyframe_insert("offset_factor", frame=scene.frame_end)
    finally:
        preferences.keyframe_new_interpolation_type = previous


def main():
    args = parse_arguments()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon = load_addon()
    scene = bpy.context.scene
    scene.streamline.port = args.port

    configure_render(scene, args)
    make_world(scene)
    streamline = make_streamline(scene, addon)
    # The curve only grows, so the geometry of the last frame contains all of it.
    scene.frame_set(scene.frame_end)
    if not addon.refresh(scene):
        sys.exit(f"Could not fetch the final streamline: {scene.streamline.status}")
    centre, radius, points = bounding_sphere(streamline)
    print(f"Final geometry: centre {tuple(round(v, 1) for v in centre)}, radius {radius:.1f} m")
    make_camera(scene, args, centre, radius, points)
    make_floor(scene, points, centre, radius)
    make_lights(scene, centre, radius)

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    if args.first is not None or args.last is not None:
        # Narrow the range last: the camera path and the final geometry above need the full one. The time
        # sent to the Builder is (frame - frame_start) / fps + offset, so the offset keeps it (frame - 1) / fps.
        first = args.first if args.first is not None else scene.frame_start
        last = args.last if args.last is not None else scene.frame_end
        scene.streamline.time_offset = (first - scene.frame_start) / scene.render.fps
        scene.frame_start, scene.frame_end = first, last
    scene.frame_set(args.still if args.still is not None else scene.frame_start)
    if args.still is not None:
        scene.render.filepath = args.output + ".png"
        bpy.ops.render.render(write_still=True)
    else:
        print(f"Rendering frames {scene.frame_start}-{scene.frame_end} at {scene.render.fps} fps")
        bpy.ops.render.render(animation=True)
    print("Streamline:", scene.streamline.status)
    addon.unregister()


main()
