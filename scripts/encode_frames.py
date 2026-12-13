"""Encodes the PNG frames written by render_lorenz.py --png into one MP4 video.

    blender -b --factory-startup --python-exit-code 1 --python scripts/encode_frames.py -- PREFIX [fps]

PREFIX is the --output given to render_lorenz.py, for example C:\\renders\\lorenz; the frames are
PREFIX_0001.png, PREFIX_0002.png, ... and the video is PREFIX.mp4.
"""

import glob
import os
import sys

import bpy # type: ignore

arguments = sys.argv[sys.argv.index("--") + 1:]
prefix = arguments[0]
fps = int(arguments[1]) if len(arguments) > 1 else 24

frames = sorted(glob.glob(prefix + "_[0-9][0-9][0-9][0-9].png"))
if not frames:
    sys.exit(f"No frames found for {prefix}")

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.sequence_editor_create()
first = bpy.data.images.load(frames[0])
width, height = first.size
render = scene.render
render.resolution_x, render.resolution_y, render.resolution_percentage = width, height, 100
render.fps, render.fps_base = fps, 1.0
scene.frame_start, scene.frame_end = 1, len(frames)

strip = scene.sequence_editor.strips.new_image("frames", frames[0], channel=1, frame_start=1)
for path in frames[1:]:
    strip.elements.append(os.path.basename(path))

settings = render.image_settings
if hasattr(settings, "media_type"):  # Blender 5: still images and video are separate media types
    settings.media_type = "VIDEO"
settings.file_format = "FFMPEG"
render.ffmpeg.format = "MPEG4"
render.ffmpeg.codec = "H264"
render.ffmpeg.constant_rate_factor = "HIGH"
render.ffmpeg.ffmpeg_preset = "GOOD"
render.filepath = prefix + ".mp4"
bpy.ops.render.render(animation=True)
print(f"Encoded {len(frames)} frames to {render.filepath}")
