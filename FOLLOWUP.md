# Follow-up: faster and better-framed Lorenz animation

> Status: Option B (delta protocol, version 4) is implemented in the Builder and the plugin. The
> analysis below is the state before that change; the render handler now appends only the new part of
> the streamline to the Blender mesh and the Builder only tubes and sends the extension. The camera
> framing and the EEVEE default are implemented in `scripts/render_lorenz.py`.

Analysis of the 60 s, 3840x2160, 24 fps render made with `scripts/render_lorenz.py`
(about 12 hours, then Blender crashed after frame 1350 of 1440). Measured on 2026-12-13
with Blender 4.5, an i9-13900 and an RTX 4080.

## Where the time went

| Item | Measurement |
|---|---|
| Builder request per frame at t=1 s | 0.8 s (38 k vertices) |
| Builder request per frame at t=30 s | about 9.5 s (1.5 M vertices) |
| Builder request per frame at t=60 s | about 22 s (3.3 M vertices) |
| New vertices per frame | only about 1-5 k |
| Cached repeat of the same request | 0.04 s |
| 4K still at t=30 s, Cycles, 64 samples + denoise | about 18 s |
| 4K still at t=30 s, EEVEE, 64 samples | about 8 s |

Causes:

- **The Builder redoes everything each frame.** It extends the cached trajectory, but re-tubes
  the whole trajectory, converts it with LINQ and reloads the script on every request.
  The cost grows with total length, not with what is new (roughly 4+ hours of the run).
- **The plugin rebuilds the whole mesh each frame.** `meshing.apply_mesh` calls `clear_geometry`,
  re-adds every vertex and sets custom normals for the full mesh.
- **Cycles is the real default.** `--engine` defaults to `CYCLES` in `parse_arguments`, although the
  module docstring says EEVEE. Cycles rebuilds the BVH of a mesh that grows to 6.5 M triangles every frame.
- **Step count triples.** The Builder scales steps by `t/20`, so `STEPS=5000` becomes 15,000 steps at t=60 s.
- **The crash is undiagnosed.** No crash log was found. Memory is a plausible cause
  (Cycles peaked at 2.2 GB at t=30 s and the mesh doubles by the end).

## Key finding: the mesh is append-only

For a time-independent field (Lorenz), the mesh at t=10 s is an exact prefix of the mesh at t=20 s:
identical first 447,576 vertices and 895,128 triangles, and the new triangles only use new indices.
"What is new at t" is therefore the slice after the previous vertex/triangle count.
This does not hold for fields that use `t`; the Builder recomputes those on every time change.

## Answer to "can Blender ask what is new at time t?"

Not natively. The same effect is reachable with the render handlers the add-on already uses.

Blender can extend a mesh before each frame render. The add-on already registers
`bpy.app.handlers.render_pre`, and `_on_render_pre` currently calls `refresh()` for
the frame's geometry before calling `depsgraph.update()`. This is the correct place
to append new mesh data.

For append-only Lorenz geometry, the mesh update method could compare the previous
vertex and triangle counts with the latest complete mesh, then add only the slice
of new vertices and triangles. It must preserve the previous geometry, add the new
vertices, and add only triangles whose indices contain new vertices. This avoids
calling `clear_geometry()` and recreating the existing vertices and polygons on
every frame.

```python
def extend_mesh(blender_mesh, mesh, previous_vertex_count):
    positions = mesh.positions[previous_vertex_count:]
    indices = mesh.indices.reshape(-1, 3)
    new_triangles = indices[
        (indices[:, 0] >= previous_vertex_count)
        | (indices[:, 1] >= previous_vertex_count)
        | (indices[:, 2] >= previous_vertex_count)
    ]
```

This example identifies the unreceived vertex positions and triangle slices from
an append-only mesh. It is not a complete Blender insertion routine: the
implementation must first add `positions` to `blender_mesh`, remap the triangle
indices to account for Blender's existing vertex offset, and add the resulting
loops and polygons. Triangles that span old and new vertices may need to remain
unchanged because their new strip boundary can be rebuilt safely only with care.

Protocol version 3 does not currently support returning deltas, so this only
removes repeated work in Blender: the Builder still receives a full geometry
request and regenerates/re-tubes the complete mesh before sending it.

### Option A (no protocol change): frozen chunks plus a live tip

1. Fetch the final mesh once at t=60 s (about 22 s, instead of hours).
2. Split it into immutable chunk objects, for example one per second of animation.
3. Show each chunk from its start frame by keyframing `hide_render`.
4. Keep one small "tip" object (a few thousand triangles), rebuilt each frame for the partial chunk.
5. Set `render.use_persistent_data = True` so Cycles/EEVEE do not rebuild unchanged chunks.

Only works for time-independent fields.

### Option B (longer term): delta protocol

Add a request field such as `fromTime` or `vertexOffset` so the Builder returns only the new
vertices and triangles. The Builder also needs to cache the tube mesh, not just the trajectory,
and stop reloading the script per request. Update both copies of `docs/PROTOCOL.md`
(plugin and Builder) and bump the protocol version.

## Camera

The attractor fills only about 40% of the frame height and sits off-centre:

- The camera aims at the origin, but the attractor's centre is at about (0.6, 1.1, 24.4).
  Final bounds: x -18.4..19.6, y -25.0..27.2, z 0.9..47.9.
- The lens is 18 mm (90 degrees horizontal) from about 112 m away.

Proposed fix:

- Move the `Origin` empty to the bounding-sphere centre of the final geometry.
- Compute the lens automatically so the attractor fills about 85% of the frame height
  (about 38 mm at the current distance; the vertical field of view of a 36 mm sensor at 16:9 is
  `2 * atan(10.125 / lens)`).
- Default `--engine` to EEVEE, as the docstring already claims.
- Optionally add a `--fill` option for the target frame fraction.

## Suggested order of work

1. Camera framing, EEVEE default, and a correct `--engine` docstring (small, no risk).
2. Option A in `render_lorenz.py` (chunks + tip + persistent data).
3. Check memory use on a full-length run, and keep per-chunk output so a crash can be resumed.
   Rendering PNG frames (`--png`) also avoids a broken MP4 after a crash.
4. Option B in both repositories, if time-dependent fields need to be animated.

## How the measurements were made

Builder started with `examples\lorenz.i` on port 48751, then timed with the pure-Python
`addon/client.py` (requests at t = 1..60 s, consecutive frames at t = 30 s, prefix comparison of
t=10 s against t=20 s), and `render_lorenz.py --still 721` for Cycles versus EEVEE.
