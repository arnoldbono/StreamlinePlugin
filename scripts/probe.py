"""Command line smoke test for a running Builder.

    python scripts/probe.py [port] [design|geometry] [time-seconds]

Needs numpy; Blender's bundled Python works too (blender -b --python scripts/probe.py -- 48750).
"""

import importlib.util
import os
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("streamline_client", os.path.join(root, "addon", "client.py"))
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
port = int(args[0]) if len(args) > 0 else 48750
mode = client.SL_MODE_DESIGN if len(args) > 1 and args[1] == "design" else client.SL_MODE_GEOMETRY
time_seconds = float(args[2]) if len(args) > 2 else 0.0

probe = client.Client()
try:
    mesh = probe.request(mode, time_seconds, port, 60.0, "Probe", (0.1, 0.1, 1.0), 0.01, 100)
except client.StreamlineError as error:
    print(f"failed: {error}", file=sys.stderr)
    sys.exit(1)
finally:
    probe.close()
low, high = mesh.bounds
print(f"vertices={len(mesh.positions)} triangles={len(mesh.indices) // 3} "
      f"bounds=({low[0]:g} {low[1]:g} {low[2]:g})-({high[0]:g} {high[1]:g} {high[2]:g})")
