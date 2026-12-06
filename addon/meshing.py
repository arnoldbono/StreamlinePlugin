"""Converts a Streamline mesh (triangles + vertex normals) into Blender mesh data."""

import numpy as np


def apply_mesh(blender_mesh, mesh):
    """Replace the geometry of `blender_mesh` in place.

    Materials and other datablock settings are kept, so shading assigned to the
    design-mode box carries over to the real geometry.
    """
    n_vert = len(mesh.positions)
    n_tri = len(mesh.indices) // 3

    blender_mesh.clear_geometry()
    if n_vert == 0 or n_tri == 0:
        blender_mesh.update()
        return

    blender_mesh.vertices.add(n_vert)
    blender_mesh.vertices.foreach_set("co", mesh.positions.ravel())

    blender_mesh.loops.add(n_tri * 3)
    blender_mesh.loops.foreach_set("vertex_index", mesh.indices)

    blender_mesh.polygons.add(n_tri)
    blender_mesh.polygons.foreach_set("loop_start", np.arange(0, n_tri * 3, 3, dtype=np.int32))
    blender_mesh.polygons.foreach_set("use_smooth", np.ones(n_tri, dtype=np.bool_))

    blender_mesh.update(calc_edges=True)
    blender_mesh.normals_split_custom_set_from_vertices(mesh.normals)
