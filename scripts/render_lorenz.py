"""Renders a 1 minute Ultra HD animation of the Lorenz streamline.

    blender -b --factory-startup --python-exit-code 1 --python scripts/render_lorenz.py -- [options]

Start StreamlineBuilder first, using the Lorenz input file:

    dotnet run --project BoonOrg.StreamlineBuilder.csproj -- --file examples\\lorenz.i --port 48750

Scene: the streamline starts at (1, 1, 1) and is integrated for 1000 steps of 0.01. Two spot lights
illuminate it. The camera follows a circle around the origin at 50 m height and always looks at the origin.
Frame f is rendered for Builder time (f - 1) / fps seconds.

Options (after the "--"):
    --port N            Builder port (default 48750)
    --output PATH       output file without extension (default //render/lorenz, next to the .blend or the cwd)
    --fps N             frames per second (default 24)
    --duration S        animation length in seconds (default 60)
    --radius M          radius of the camera circle in metres (default 100; the attractor is 50 m tall)
    --height M          height of the camera circle in metres (default 50)
    --lens MM           camera focal length (default 18)
    --engine NAME       EEVEE (default), CYCLES or WORKBENCH
    --png               write a PNG per frame instead of one MP4 video
    --scale PERCENT     resolution percentage, e.g. 25 for a quick preview (default 100 = 3840 x 2160)
    --still FRAME       render only this frame to <output>.png
"""

import argparse
import importlib.util
import math
import os
import sys

import bpy # type: ignore
from mathutils import Vector # type: ignore

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SEED = (1.0, 1.0, 1.0)
STEP_SIZE = 0.01
STEPS = 5000
WIDTH, HEIGHT = 3840, 2160


def parse_arguments():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Render the Lorenz streamline animation.")
    parser.add_argument("--port", type=int, default=48750)
    parser.add_argument("--output", default=os.path.join(os.getcwd(), "render", "lorenz"))
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--duration", type=float, default=60.0)
    parser.add_argument("--radius", type=float, default=100.0)
    parser.add_argument("--height", type=float, default=50.0)
    parser.add_argument("--lens", type=float, default=18.0)
    parser.add_argument("--engine", choices=("CYCLES", "EEVEE", "WORKBENCH"), default="CYCLES")
    parser.add_argument("--png", action="store_true")
    parser.add_argument("--scale", type=int, default=100)
    parser.add_argument("--still", type=int)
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
        scene.cycles.samples = 64
        scene.cycles.use_denoising = True

    render.filepath = args.output
    settings = render.image_settings
    if args.still is not None or args.png:
        settings.file_format = "PNG"
        settings.color_mode = "RGB"
        if args.still is None:
            render.filepath = args.output + "_"
        return
    if hasattr(settings, "media_type"):  # Blender 5: still images and video are separate media types
        settings.media_type = "VIDEO"
    settings.file_format = "FFMPEG"
    render.ffmpeg.format = "MPEG4"
    render.ffmpeg.codec = "H264"
    render.ffmpeg.constant_rate_factor = "HIGH"
    render.ffmpeg.ffmpeg_preset = "GOOD"


def make_world(scene):
    world = bpy.data.worlds.new("Dark")
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.01, 0.012, 0.02, 1.0)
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
    shader.inputs["Base Color"].default_value = (1.0, 0.35, 0.05, 1.0)
    shader.inputs["Roughness"].default_value = 0.25
    shader.inputs["Emission Color"].default_value = (1.0, 0.25, 0.02, 1.0)
    shader.inputs["Emission Strength"].default_value = 0.6
    mesh.materials.append(material)

    settings = scene.streamline
    settings.mode = "GEOMETRY"
    if not addon.refresh(scene):
        sys.exit(f"Could not fetch the streamline: {settings.status}")
    print(settings.status)
    return obj


def bounding_sphere(obj):
    corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    centre = sum(corners, Vector()) / len(corners)
    return centre, max((corner - centre).length for corner in corners)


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
    power = 1000.0 * (distance / 5.0) ** 2
    cone = 2.0 * math.atan(1.3 * radius / distance)
    placements = (
        ("KeyLight", (0.7, -0.7, 0.9), (1.0, 0.85, 0.7)),
        ("FillLight", (-0.8, 0.6, 0.5), (0.6, 0.75, 1.0)),
    )
    for name, direction, colour in placements:
        light = bpy.data.lights.new(name, "SPOT")
        light.energy = power
        light.color = colour
        light.spot_size = min(cone, math.radians(170.0))
        light.spot_blend = 0.3
        light.shadow_soft_size = 0.5
        obj = link(scene, bpy.data.objects.new(name, light))
        obj.location = centre + Vector(direction).normalized() * distance
        aim_at(obj, target)


def make_camera(scene, args):
    origin = link(scene, bpy.data.objects.new("Origin", None))

    bpy.ops.curve.primitive_bezier_circle_add(radius=args.radius, location=(0, 0, args.height))
    path = bpy.context.object
    path.name = "CameraPath"

    camera_data = bpy.data.cameras.new("Camera")
    camera_data.lens = args.lens
    camera_data.clip_end = 1000.0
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
    make_camera(scene, args)
    streamline = make_streamline(scene, addon)
    centre, radius = bounding_sphere(streamline)
    make_lights(scene, centre, radius)

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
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
