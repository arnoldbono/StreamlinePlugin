# StreamlinePlugin

Blender add-on that shows live geometry produced by **StreamlineBuilder** (a separate C# TCP server,
see the StreamlineBuilder repo). The Plugin is the TCP client; everything runs on `127.0.0.1`.

Blender has no C++ add-on API, and the add-on does not need one: it is pure Python (`socket`, `struct` and
NumPy, which ships with Blender), so it is platform independent and has no build step.

* `addon/client.py` – TCP client for the wire protocol: validation, stale-connection retry and the
  design-mode sphere. Has no `bpy` dependency.
* `addon/meshing.py` – converts the received triangles and vertex normals into a Blender mesh
  (`foreach_set` + custom normals), or appends a delta to the mesh it built before.
* `addon/__init__.py` – the Blender extension (operators, panels, handlers).

Protocol: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Behaviour

* **Seed** – place the 3D cursor at the desired world-space starting point before creating the object.
  The first request records that origin as its seed. Moving the object does not change the seed;
  renaming it creates a new streamline. The seed is retained in the Blender file for reconnections.
* **Design mode** – the object shows a sphere at the seed with the tube radius, without integration. Assign
  materials/shading to the object as usual; they are kept when the real geometry replaces the sphere.
* **Geometry mode** – the object shows the real mesh.
* **Streamline objects** – every click on *Create Streamline Object* adds another mesh object; any mesh
  object can also be turned into a streamline with the *Streamline* checkbox in the Properties editor's
  Object tab. *Update Now*, frame changes and renders refresh all streamline objects in the scene.
* **Static collections** – enter the input file's collection name in *Collection Name* and click
  *Update Now*. The plugin creates or updates the named Blender collection with all its meshes and
  PBR materials. Leave the field empty to disable it. Static collections load once per scene and
  Builder port; *Update Now* reloads them after an input change. Unrelated objects in an existing
  Blender collection are left untouched. Save the `.blend` with the collection name to load it
  automatically before distributed rendering; every worker needs this updated plugin.
* **Integration** – each streamline object has its own *Step Size* (default `0.01`, signed and nonzero) and
  *Steps* (default `100`) in the *Streamline* panel of the Object tab. Negative step sizes integrate
  backwards, so one streamline can run forwards and another backwards.
* **Rendering** – with *Real Geometry When Rendering* (default) the real geometry is used for renders even
  in Design mode. Before every rendered frame the Plugin requests the mesh for that frame's time
  (`(frame - start frame) / fps + time offset`, in seconds) and goes back to the sphere afterwards.
* **Incremental geometry** – for a streamline whose script does not use `t`, the mesh only grows when the time
  (and with it the step count) grows. The Plugin then asks the Builder for the extension only (protocol
  version 4) and appends the new vertices and triangles to the Blender mesh, in the viewport and before each
  rendered frame. Anything else (time-dependent script, changed settings, time going backwards, a moved,
  rotated or scaled object, a restarted Builder) replaces the whole mesh.
* In the viewport the geometry is refreshed on every frame change (*Update On Frame Change*) or with
  *Update Now*.
* **Connection** – the Streamline tab shows *Disconnect* while connected and *Connect* otherwise (after
  *Disconnect* or after a request failed and dropped the connection). *Connect* opens a fresh
  connection; *Update Now* also reconnects automatically.

## Install (Blender 4.2 or newer)

1. Build or take `dist/streamline_plugin-2.1.0.zip` (see below).
2. Blender: *Edit > Preferences > Get Extensions*, open the drop-down (top right) and choose
   *Install from Disk…*, select the zip. Enable the add-on.
   (Command line: `blender --command extension install-file -r user_default --enable streamline_plugin-2.1.0.zip`.)
3. 3D Viewport: press `N`, open the **Streamline** tab, click *Create Streamline Object*.

The extension asks for the "network" permission; it only connects to localhost.
After installing a new version restart Blender or disable and re-enable the add-on.
The builder and the plugin must use protocol version 4; reinstall the extension if they disagree.

## Package

```powershell
New-Item -ItemType Directory -Force dist | Out-Null
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" --command extension build --source-dir addon --output-dir dist
```

On macOS, run the following commands in the StreamlinePlugin repository directory:

```bash
mkdir -p dist
"/Applications/Blender.app/Contents/MacOS/blender" --command extension build \
  --source-dir addon --output-dir dist
```

This creates `dist\streamline_plugin-2.1.0.zip` on Windows or `dist/streamline_plugin-2.1.0.zip` on macOS.
`python scripts\probe.py [port] [design|geometry] [time]`
(needs NumPy) is a command line smoke test for a running Builder.

## Render the Lorenz animation

`scripts\render_lorenz.py` builds the scene and renders a 1 minute, 3840 × 2160 animation (24 fps, 1440 frames):
a streamline from (1, 1, 1) with 5000 steps of 0.01, as a red metal tube, lit by two spot lights, over a large
floor plane that catches its shadows, seen by a camera that follows a circle around the centre of the final
geometry and always looks at that centre. The Builder scales the step count
over time, so the Lorenz curve becomes much denser near the end of the minute. Start the Builder with the Lorenz
field first:

```powershell
dotnet run --project C:\Development\BoonOrg.StreamlineBuilder\BoonOrg.StreamlineBuilder.csproj -- --file C:\Development\BoonOrg.StreamlineBuilder\examples\lorenz.i --port 48750
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\render_lorenz.py -- --output C:\renders\lorenz
```

On macOS, start the Builder in its repository directory, then run the Blender executable from a separate terminal:

```bash
dotnet run --project "$HOME/Development/BoonOrg.StreamlineBuilder/BoonOrg.StreamlineBuilder.csproj" -- \
  --file "$HOME/Development/BoonOrg.StreamlineBuilder/examples/Horns.i" --port 48750
```

In the StreamlinePlugin repository directory, render the animation:

```bash
mkdir -p "$HOME/renders"
"/Applications/Blender.app/Contents/MacOS/blender" -b --factory-startup \
  --python-exit-code 1 --python scripts/render_lorenz.py -- \
  --output "$HOME/renders/lorenz"
```

The result is `$HOME/renders/lorenz<first>-<last>.mp4`. To keep a long render recoverable as PNG frames, use:

```bash
"/Applications/Blender.app/Contents/MacOS/blender" -b --factory-startup \
  --python-exit-code 1 --python scripts/render_lorenz.py -- \
  --png --output "$HOME/renders/lorenz"
"/Applications/Blender.app/Contents/MacOS/blender" -b --factory-startup \
  --python-exit-code 1 --python scripts/encode_frames.py -- \
  "$HOME/renders/lorenz"
```

The result is `C:\renders\lorenz<first>-<last>.mp4`. Useful options: `--duration 5` (a 5 second animation),
`--png` (one PNG per frame), `--engine CYCLES` (default is EEVEE), `--scale 25` (quick preview), `--still 360`
(one frame), `--fill`, `--radius`, `--height`, `--lens`; see the script header.

For long runs, use `--png`: Blender writes one recoverable frame at a time and does not overwrite existing
frames, so running the same command again continues after the last frame on disk. Then encode the frames with
`scripts\encode_frames.py`:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\render_lorenz.py -- --png --output C:\renders\lorenz
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\encode_frames.py -- C:\renders\lorenz
```

The 1 minute 4K EEVEE render took about 1 hour 40 minutes on an i9-13900 with an RTX 4080 (the frames get slower as the
mesh grows to 3.2 million vertices).

The script fetches the geometry of the last frame first. The camera circle is centred on that geometry (radius
2.2 times and height 0.9 times the geometry's radius, so the camera is close), and the lens is computed so the
geometry fills `--fill` (default 0.85) of the frame height from every position on the circle. `--radius`,
`--height` and `--lens` override the computed values.

EEVEE is substantially faster than 64-sample Cycles for 4K stills. See
[FOLLOWUP.md](FOLLOWUP.md) for the measured performance, the append-only mesh optimization, and the suggested
rendering improvements.

The Builder remembers the first seed of each object name, so restart it if you change the seed in the script.

## Test

`scripts\test_client.py` checks the protocol client against an in-process fake Builder and needs no Builder:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\test_client.py
```

The integration tests need a running StreamlineBuilder:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python scripts\test_blender.py
```

`scripts\test_blender_delta.py` checks that incrementally extended meshes equal freshly fetched ones, also while
rendering. It needs a Builder with a time-independent field, started with a new seed registration (restart it
between runs), for example the Lorenz input:

```powershell
dotnet run --project C:\Development\BoonOrg.StreamlineBuilder\BoonOrg.StreamlineBuilder.csproj -- --file C:\Development\BoonOrg.StreamlineBuilder\examples\lorenz.i --port 48751
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\test_blender_delta.py -- 48751
```

With BoonOrg.StreamlineBuilder running on port 48750 using its `tests\time-field.i` input:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\test_streamline.py -- 48750
```

With the Builder running using `examples/Horns.i`, run
`blender -b --factory-startup --python-exit-code 1 --python scripts/test_collection.py -- 48750`
to check collection import, materials, scene reload and render-time refresh.
