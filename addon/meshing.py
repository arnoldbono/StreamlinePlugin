"""Converts a Streamline mesh (triangles + vertex normals) into Blender mesh data."""

import numpy as np


class _Buffer:
    """Append-only NumPy array with amortized growth."""

    def __init__(self, dtype, width=1):
        self._data = np.empty((0, width), dtype=dtype)
        self._size = 0

    def clear(self):
        self._size = 0

    def append(self, rows):
        rows = rows.reshape(-1, self._data.shape[1])
        end = self._size + len(rows)
        if end > len(self._data):
            grown = np.empty((max(end, 2 * len(self._data)), self._data.shape[1]), dtype=self._data.dtype)
            grown[:self._size] = self._data[:self._size]
            self._data = grown
        self._data[self._size:end] = rows
        self._size = end

    @property
    def flat(self):
        return self._data[:self._size].ravel()

    @property
    def rows(self):
        return self._data[:self._size]


class Geometry:
    """Everything sent for one Blender mesh so far.

    The Blender API can only set a whole attribute at once, so the complete arrays are kept
    here and a delta is appended to them instead of being read back from Blender.
    """

    def __init__(self):
        self.positions = _Buffer(np.float32, 3)
        self.normals = _Buffer(np.float32, 3)
        self.indices = _Buffer(np.int32)

    def clear(self):
        self.positions.clear()
        self.normals.clear()
        self.indices.clear()


def apply_mesh(blender_mesh, mesh, geometry=None):
    """Write `mesh` into `blender_mesh` in place.

    Materials and other datablock settings are kept, so shading assigned to the
    design-mode sphere carries over to the real geometry.

    Without `geometry` the mesh is a complete mesh that replaces the existing geometry. With
    `geometry`, a mesh with `replace` False only extends what `geometry` and `blender_mesh`
    hold: the vertices and triangles that are new are appended and nothing else is rewritten.
    Returns the number of degenerate triangles that were skipped.
    """
    extend = geometry is not None and not mesh.replace
    if extend and (len(blender_mesh.vertices) != mesh.base_vertices
                   or len(geometry.positions.rows) != mesh.base_vertices):
        raise ValueError("the mesh to extend does not match the Blender mesh")

    n_vert = len(mesh.positions)
    triangles = mesh.indices.reshape(-1, 3)
    # Triangles that repeat a vertex crash Blender when custom normals are set.
    valid = ((triangles[:, 0] != triangles[:, 1]) & (triangles[:, 1] != triangles[:, 2])
             & (triangles[:, 0] != triangles[:, 2]))
    dropped = int(len(triangles) - np.count_nonzero(valid))
    new_indices = np.ascontiguousarray(triangles[valid]).ravel()
    n_new_tri = len(new_indices) // 3

    if extend and n_vert == 0 and n_new_tri == 0:
        return dropped  # nothing changed
    if not extend:
        blender_mesh.clear_geometry()
        if geometry is not None:
            geometry.clear()
        if n_vert == 0 or n_new_tri == 0:
            blender_mesh.update()
            return dropped

    if geometry is None:
        positions, normals, indices = mesh.positions, mesh.normals, new_indices
    else:
        geometry.positions.append(mesh.positions)
        geometry.normals.append(mesh.normals)
        geometry.indices.append(new_indices)
        positions, normals, indices = geometry.positions.rows, geometry.normals.rows, geometry.indices.flat
    n_tri = len(indices) // 3

    blender_mesh.vertices.add(n_vert)
    blender_mesh.vertices.foreach_set("co", positions.ravel())

    blender_mesh.loops.add(n_new_tri * 3)
    blender_mesh.loops.foreach_set("vertex_index", indices)

    blender_mesh.polygons.add(n_new_tri)
    blender_mesh.polygons.foreach_set("loop_start", np.arange(0, n_tri * 3, 3, dtype=np.int32))
    blender_mesh.polygons.foreach_set("use_smooth", np.ones(n_tri, dtype=np.bool_))

    blender_mesh.update(calc_edges=True)
    blender_mesh.normals_split_custom_set_from_vertices(normals)
    return dropped
