# StreamlinePlugin

Blender add-on that shows live geometry produced by **StreamlineBuilder** (a separate C# TCP server,
see the StreamlineBuilder repo). The Plugin is the TCP client; everything runs on `127.0.0.1`.

Blender has no C++ add-on API, and the add-on does not need one: it is pure Python (`socket`, `struct` and
NumPy, which ships with Blender), so it is platform independent and has no build step.

* `addon/client.py` – TCP client for the wire protocol: validation, stale-connection retry and the
  design-mode sphere. Has no `bpy` dependency.
* `addon/meshing.py` – converts the received triangles and vertex normals into a Blender mesh
  (`foreach_set` + custom normals).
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
* **Integration** – each streamline object has its own *Step Size* (default `0.01`, signed and nonzero) and
  *Steps* (default `100`) in the *Streamline* panel of the Object tab. Negative step sizes integrate
  backwards, so one streamline can run forwards and another backwards.
* **Rendering** – with *Real Geometry When Rendering* (default) the real geometry is used for renders even
  in Design mode. Before every rendered frame the Plugin requests a fresh mesh for that frame's time
  (`(frame - start frame) / fps + time offset`, in seconds) and goes back to the sphere afterwards.
* In the viewport the geometry is refreshed on every frame change (*Update On Frame Change*) or with
  *Update Now*.
* **Connection** – the Streamline tab shows *Disconnect* while connected and *Connect* otherwise (after
  *Disconnect* or after a request failed and dropped the connection). *Connect* opens a fresh
  connection; *Update Now* also reconnects automatically.

## Install (Blender 4.2 or newer)

1. Build or take `dist/streamline_plugin-2.0.0.zip` (see below).
2. Blender: *Edit > Preferences > Get Extensions*, open the drop-down (top right) and choose
   *Install from Disk…*, select the zip. Enable the add-on.
   (Command line: `blender --command extension install-file -r user_default --enable streamline_plugin-2.0.0.zip`.)
3. 3D Viewport: press `N`, open the **Streamline** tab, click *Create Streamline Object*.

The extension asks for the "network" permission; it only connects to localhost.
After installing a new version restart Blender or disable and re-enable the add-on.
The builder and the plugin must use protocol version 3; reinstall the extension if they disagree.

## Package

```powershell
New-Item -ItemType Directory -Force dist | Out-Null
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" --command extension build --source-dir addon --output-dir dist
```

This creates `dist\streamline_plugin-2.0.0.zip`. `python scripts\probe.py [port] [design|geometry] [time]`
(needs NumPy) is a command line smoke test for a running Builder.

## Test

`scripts\test_client.py` checks the protocol client against an in-process fake Builder and needs no Builder:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\test_client.py
```

The integration tests need a running StreamlineBuilder:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python scripts\test_blender.py
```

With BoonOrg.StreamlineBuilder running on port 48750 using its `tests\time-field.i` input:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 --python scripts\test_streamline.py -- 48750
```
