"""Protocol test of addon/client.py against an in-process fake Builder (no Builder needed).

    python scripts/test_client.py
    blender -b --factory-startup --python-exit-code 1 --python scripts/test_client.py
"""

import importlib.util
import os
import socket
import struct
import threading

import numpy as np

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("streamline_client", os.path.join(root, "addon", "client.py"))
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)

REQUEST = struct.Struct("<IIIIdII3ddIIIQ")
RESPONSE = struct.Struct("<IIIIII3f3f")
EXTENSION = struct.Struct("<QIIII")

POSITIONS = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype="<f4")
NORMALS = np.array([[0, 0, 1]] * 4, dtype="<f4")
INDICES = np.array([0, 1, 2, 0, 2, 3], dtype="<u4")
# A later, longer mesh: the second half of its vertices and the last two triangles are new,
# and the first of those triangles reuses the old vertex 3 as the old last ring does.
POSITIONS2 = np.concatenate([POSITIONS, POSITIONS + 10])
NORMALS2 = np.concatenate([NORMALS, NORMALS])
INDICES2 = np.concatenate([INDICES, np.array([3, 4, 5, 4, 6, 5], dtype="<u4")])
MESH_ID = 0x1122334455667788


class FakeBuilder:
    """Serves one connection at a time; `behaviour` can tweak the next response."""

    def __init__(self):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        self.requests = []
        self.status = 0
        self.indices = INDICES
        self.longer = False         # serve the longer mesh
        self.mesh_id = MESH_ID      # current lineage
        self.reported = set()       # (vertices, triangles) totals reported for the lineage
        self.wrong_base = False     # claim to extend a mesh the client does not hold
        self.drop_after_request = False
        self.collection_no_material = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    @staticmethod
    def _read(connection, size):
        data = b""
        while len(data) < size:
            chunk = connection.recv(size - len(data))
            if not chunk:
                raise ConnectionError
            data += chunk
        return data

    def _mesh(self):
        if self.longer:
            return POSITIONS2, NORMALS2, INDICES2
        return POSITIONS, NORMALS, self.indices

    def _serve(self, connection):
        try:
            while True:
                fields = REQUEST.unpack(self._read(connection, REQUEST.size))
                name = self._read(connection, fields[5]).decode("utf-8")
                self.requests.append((fields, name))
                if self.drop_after_request:
                    self.drop_after_request = False
                    return
                request_type, known_vertices, known_triangles, mesh_id = fields[2], *fields[12:15]
                bounds = (-1, -2, -3, 4, 5, 6) if request_type == 3 else (-1, 0, 1, 3, 4, 5)
                if self.status != 0:
                    connection.sendall(RESPONSE.pack(0x53524C53, 4, self.status, request_type, 0, 0, *bounds)
                                       + EXTENSION.pack(0, 0, 0, 0, 0))
                    continue
                positions, normals, indices = self._mesh()
                if request_type == 4:
                    mesh_name = b"mesh1"
                    material_name = b"" if self.collection_no_material else b"gold"
                    values = (0.0,) * 6 if self.collection_no_material else (0.8, 0.2, 0.2, 1.0, 0.5, 0.3)
                    connection.sendall(
                        RESPONSE.pack(0x53524C53, 4, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0)
                        + EXTENSION.pack(0, 0, 0, 0, 0)
                        + struct.pack("<I", 1)
                        + struct.pack("<IIIII6f", len(mesh_name), len(material_name), len(positions),
                                      len(indices) // 3, bool(material_name), *values)
                        + mesh_name + material_name
                        + positions.tobytes() + normals.tobytes() + indices.tobytes())
                    continue
                if request_type == 2:
                    connection.sendall(RESPONSE.pack(0x53524C53, 4, 0, 2, 0, 0, *bounds)
                                       + EXTENSION.pack(0, 0, 0, 0, 0))
                    continue
                extend = (mesh_id == self.mesh_id and (known_vertices, known_triangles) in self.reported)
                base_vertices, base_triangles = (known_vertices, known_triangles) if extend else (0, 0)
                base_vertices_sent, base_triangles_sent = base_vertices, base_triangles
                if self.wrong_base and extend:
                    base_vertices_sent += 1
                self.reported.add((len(positions), len(indices) // 3))
                connection.sendall(
                    RESPONSE.pack(0x53524C53, 4, 0, 3, len(positions) - base_vertices,
                                  len(indices) // 3 - base_triangles, *bounds)
                    + EXTENSION.pack(self.mesh_id, 0 if extend else 1, base_vertices_sent, base_triangles_sent, 0))
                connection.sendall(positions[base_vertices:].tobytes() + normals[base_vertices:].tobytes()
                                   + indices[base_triangles * 3:].tobytes())
        except (ConnectionError, OSError):
            pass
        finally:
            connection.close()

    def close(self):
        self.listener.close()


failed = False


def check(condition, message):
    global failed
    print(("PASS " if condition else "FAIL ") + message)
    failed = failed or not condition


def raises(function, text):
    try:
        function()
    except client.StreamlineError as error:
        return text in str(error)
    return False


builder = FakeBuilder()
c = client.Client()
args = (client.SL_MODE_GEOMETRY, 1.5, builder.port, 5.0, "Name", (1, 2, 3), 0.01, 100)

mesh = c.request(*args)
check(c.connected, "connected after first request")
check(np.array_equal(mesh.positions, POSITIONS) and mesh.positions.dtype == np.float32, "positions received")
check(np.array_equal(mesh.normals, NORMALS), "normals received")
check(mesh.indices.dtype == np.int32 and list(mesh.indices) == list(INDICES), "indices received as int32")
check(mesh.bounds == ((-1.0, -2.0, -3.0), (4.0, 5.0, 6.0)), "bounds received")
check(mesh.replace and (mesh.base_vertices, mesh.base_triangles) == (0, 0), "first mesh replaces")
check(c.held_vertices("Name") == 4, "client tracks the held vertices")
fields, name = builder.requests[0]
check(fields[:3] == (0x51524C53, 4, 3) and fields[4] == 1.5 and name == "Name", "request header and name")
check(fields[6] == 1 and fields[7:10] == (1.0, 2.0, 3.0) and fields[10] == 0.01 and fields[11] == 100,
      "first request registers the seed with the integration parameters")
check(fields[12:15] == (0, 0, 0), "first request holds no mesh")

mesh = c.request(*args)
fields, _ = builder.requests[1]
check(fields[6] == 0 and fields[7:10] == (0.0, 0.0, 0.0), "second request sends the name only")
check(fields[12:15] == (4, 2, MESH_ID), "second request sends the held mesh")
check(not mesh.replace and len(mesh.positions) == 0 and len(mesh.indices) == 0
      and (mesh.base_vertices, mesh.base_triangles) == (4, 2), "same mesh again is an empty delta")

builder.longer = True
mesh = c.request(*args)
check(not mesh.replace and (mesh.base_vertices, mesh.base_triangles) == (4, 2), "longer mesh extends the held one")
check(np.array_equal(mesh.positions, POSITIONS + 10) and list(mesh.indices) == [3, 4, 5, 4, 6, 5],
      "delta holds only the new vertices and triangles, with absolute indices")
check(mesh.total_vertices == 8 and mesh.total_triangles == 4 and c.held_vertices("Name") == 8,
      "totals include the held mesh")

c.forget_mesh("Name")
mesh = c.request(*args)
check(mesh.replace and mesh.base_vertices == 0 and len(mesh.positions) == 8, "forgotten mesh is requested in full")
check(builder.requests[-1][0][12:15] == (0, 0, 0), "forgotten mesh is requested with meshId 0")

builder.mesh_id += 1
mesh = c.request(*args)
check(mesh.replace and len(mesh.positions) == 8, "new lineage replaces the held mesh")
builder.longer = False
builder.mesh_id += 1
builder.reported.clear()

sphere = c.request(client.SL_MODE_DESIGN, *args[1:])
check(builder.requests[-1][0][2] == 2, "design mode requests bounds")
check(c.held_vertices("Name") == 0, "design mode forgets the held mesh")
check(sphere.bounds == ((-1.0, 0.0, 1.0), (3.0, 4.0, 5.0)), "sphere bounds")
check(np.allclose(np.linalg.norm(sphere.positions - (1, 2, 3), axis=1), 2), "sphere has the requested center and radius")
check(np.allclose(sphere.normals, (sphere.positions - (1, 2, 3)) / 2), "sphere normals are radial")
triangles = sphere.indices.reshape(-1, 3)
a, b, cc = (sphere.positions[triangles[:, i]] for i in range(3))
check(np.all(np.einsum("ij,ij->i", np.cross(b - a, cc - a), sphere.normals[triangles[:, 0]]) > 0),
      "sphere triangles are nondegenerate and wind outwards")

# A dropped connection (Builder restart) is replaced once, registering the seed again.
builder.drop_after_request = True
mesh = c.request(*args)
check(len(mesh.positions) == 4, "stale connection is retried")
check(builder.requests[-1][0][6] == 1, "seed registered again after reconnect")

# A Builder that extends a mesh we do not hold is not trusted; the retry asks for everything.
builder.longer = True
builder.wrong_base = True
count = len(builder.requests)
mesh = c.request(*args)
check(mesh.replace and len(mesh.positions) == 8, "extension of a mesh that is not held is rejected and refetched in full")
check(builder.requests[count][0][12:15] == (4, 2, builder.mesh_id) and builder.requests[-1][0][12:15] == (0, 0, 0),
      "the retry after a lineage mismatch asks for the complete mesh")
builder.wrong_base = False
builder.longer = False
c.forget_mesh("Name")

# Builder errors keep the connection and are not retried.
builder.status = 1
count = len(builder.requests)
check(raises(lambda: c.request(*args), "status 1"), "Builder error status is reported")
check(len(builder.requests) == count + 1 and c.connected, "Builder error is not retried and keeps the connection")
builder.status = 0
check(len(c.request(*args).positions) == 4, "connection is in sync after a Builder error")

c.forget_mesh("Name")
builder.indices = np.array([0, 1, 9], dtype="<u4")
check(raises(lambda: c.request(*args), "out-of-range"), "out-of-range index is rejected")
check(not c.connected, "connection dropped after a protocol error")
check(c.held_vertices("Name") == 0, "a rejected mesh is not held")
builder.indices = INDICES

# Static collections do not register seeds or change the held streamline mesh.
items = c.request_collection("Horn Collection", builder.port, 5.0)
check(len(items) == 1 and items[0].name == "mesh1" and items[0].material_name == "gold",
      "collection mesh and material names are received")
check(np.array_equal(items[0].mesh.positions, POSITIONS) and
      np.allclose(items[0].material_values, (0.8, 0.2, 0.2, 1, 0.5, 0.3)),
      "collection geometry and PBR values are received")
fields, name = builder.requests[-1]
check(fields[2] == 4 and fields[6:15] == (0, 0, 0, 0, 0, 0, 0, 0, 0) and name == "Horn Collection",
      "collection request carries no seed or integration settings")
builder.collection_no_material = True
item = c.request_collection("unshaded", builder.port, 5.0)[0]
check(item.material_name is None and item.material_values is None, "collection supports a mesh without material")
builder.collection_no_material = False
builder.status = 4
check(raises(lambda: c.request_collection("missing", builder.port, 5.0), "not found"),
      "missing collection is reported")
builder.status = 0
check(len(c.request(*args).positions) == 4, "streamline request works after collection error")
builder.indices = np.array([0, 1, 9], dtype="<u4")
check(raises(lambda: c.request_collection("Horn Collection", builder.port, 5.0), "invalid collection mesh data"),
      "collection rejects out-of-range indices")
builder.indices = INDICES
c.forget_mesh("Name")

# Argument validation.
check(raises(lambda: c.request(client.SL_MODE_GEOMETRY, 0, builder.port, 5.0, "", (0, 0, 0), 0.01, 1), "object name"),
      "empty name rejected")
check(raises(lambda: c.request(client.SL_MODE_GEOMETRY, float("nan"), builder.port, 5.0, "x", (0, 0, 0), 0.01, 1),
             "finite"), "non-finite time rejected")
check(raises(lambda: c.request(client.SL_MODE_GEOMETRY, 0, builder.port, 5.0, "x", (0, 0, 0), 0.0, 1), "nonzero"),
      "zero step size rejected")
check(raises(lambda: c.request(client.SL_MODE_GEOMETRY, 0, builder.port, 5.0, "x", (0, 0, 0), 0.01, 0), "positive"),
      "zero steps rejected")

c.disconnect()
check(not c.connected, "disconnect closes the connection")
check(len(c.request(*args).positions) == 4, "request reconnects automatically")

builder.close()
c.close()
dead = socket.socket()
dead.bind(("127.0.0.1", 0))
dead_port = dead.getsockname()[1]
dead.close()
check(raises(lambda: c.connect(dead_port, 2.0), "to StreamlineBuilder"), "dead port reports an error")
check(not c.connected, "not connected after failed connect")

print("RESULT:", "FAILED" if failed else "ALL PASSED")
raise SystemExit(1 if failed else 0)
