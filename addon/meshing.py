"""Converts a Streamline mesh (triangles + vertex normals) into Blender mesh data."""

import numpy as np


def apply_mesh(blender_mesh, mesh):
    """Replace the geometry of `blender_mesh` in place.

    Materials and other datablock settings are kept, so shading assigned to the
    design-mode sphere carries over to the real geometry.
    Returns the number of degenerate triangles that were skipped.
    """
    n_vert = len(mesh.positions)
    triangles = mesh.indices.reshape(-1, 3)
    # Triangles that repeat a vertex crash Blender when custom normals are set.
    valid = ((triangles[:, 0] != triangles[:, 1]) & (triangles[:, 1] != triangles[:, 2])
             & (triangles[:, 0] != triangles[:, 2]))
    dropped = int(len(triangles) - np.count_nonzero(valid))
    indices = np.ascontiguousarray(triangles[valid]).ravel()
    n_tri = len(indices) // 3

    blender_mesh.clear_geometry()
    if n_vert == 0 or n_tri == 0:
        blender_mesh.update()
        return dropped

    blender_mesh.vertices.add(n_vert)
    blender_mesh.vertices.foreach_set("co", mesh.positions.ravel())

    blender_mesh.loops.add(n_tri * 3)
    blender_mesh.loops.foreach_set("vertex_index", indices)

    blender_mesh.polygons.add(n_tri)
    blender_mesh.polygons.foreach_set("loop_start", np.arange(0, n_tri * 3, 3, dtype=np.int32))
    blender_mesh.polygons.foreach_set("use_smooth", np.ones(n_tri, dtype=np.bool_))

    blender_mesh.update(calc_edges=True)
    blender_mesh.normals_split_custom_set_from_vertices(mesh.normals)
    return dropped
