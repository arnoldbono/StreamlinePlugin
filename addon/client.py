"""Pure Python client for the StreamlineBuilder wire protocol (see docs/PROTOCOL.md).

Deliberately free of any bpy import so it can also be used from plain Python scripts.
"""

import math
import socket
import struct

import numpy as np

PROTOCOL_VERSION = 4
REQUEST_MAGIC = 0x51524C53   # bytes "SLRQ"
RESPONSE_MAGIC = 0x53524C53  # bytes "SLRS"

# Sanity limits so a corrupt header can never trigger a huge allocation.
MAX_VERTICES = 50_000_000
MAX_TRIANGLES = 100_000_000
MAX_NAME_BYTES = 1024

SL_MODE_DESIGN = 0    # request bounds only, expose them as a sphere mesh
SL_MODE_GEOMETRY = 1  # request geometry; only what is new when the Builder can extend the held mesh

_TYPE_BOUNDS = 2
_TYPE_GEOMETRY_DELTA = 3
_TYPE_COLLECTION = 4
_STATUS_OK = 0
_FLAG_REPLACE = 1

_REQUEST = struct.Struct("<IIIIdII3ddIIIQ")
_RESPONSE = struct.Struct("<IIIIII3f3f")
_RESPONSE_EXTENSION = struct.Struct("<QIIII")
_COLLECTION_ITEM = struct.Struct("<IIIII6f")
assert _REQUEST.size == 84 and _RESPONSE.size == 48 and _RESPONSE_EXTENSION.size == 24

HOST = "127.0.0.1"
_CHUNK = 1 << 20


class StreamlineError(RuntimeError):
    pass


class BuilderError(StreamlineError):
    """Error reported by the Builder itself; the connection stays usable."""


class Mesh:
    """Indexed triangle mesh with one normal per vertex.

    With `replace` False the arrays hold only what is new: vertices from `base_vertices` on and
    triangles from `base_triangles` on. Indices are absolute into the complete mesh, so new
    triangles may use vertices the caller already holds. `bounds` always cover the complete mesh.
    """

    def __init__(self, positions, normals, indices, bounds, replace=True, base_vertices=0, base_triangles=0):
        self.positions = positions  # float32 (N, 3)
        self.normals = normals      # float32 (N, 3)
        self.indices = indices      # int32 (M * 3,)
        self.bounds = bounds        # (min xyz, max xyz)
        self.replace = replace
        self.base_vertices = base_vertices
        self.base_triangles = base_triangles

    @property
    def total_vertices(self):
        return self.base_vertices + len(self.positions)

    @property
    def total_triangles(self):
        return self.base_triangles + len(self.indices) // 3


class CollectionItem:
    def __init__(self, name, mesh, material_name, material_values):
        self.name = name
        self.mesh = mesh
        self.material_name = material_name
        self.material_values = material_values


def make_sphere(low, high):
    """Create a small smooth sphere within the reported bounds."""
    segments, rings = 16, 8
    normals = [(0.0, 0.0, 1.0)]
    for ring in range(1, rings):
        theta = math.pi * ring / rings
        for segment in range(segments):
            phi = 2 * math.pi * segment / segments
            normals.append((math.sin(theta) * math.cos(phi),
                            math.sin(theta) * math.sin(phi), math.cos(theta)))
    normals.append((0.0, 0.0, -1.0))
    indices = []
    bottom = len(normals) - 1
    for segment in range(segments):
        next_segment = (segment + 1) % segments
        indices.extend((0, 1 + segment, 1 + next_segment))
        for ring in range(rings - 2):
            upper = 1 + ring * segments
            lower = upper + segments
            indices.extend((upper + segment, lower + segment, lower + next_segment,
                            upper + segment, lower + next_segment, upper + next_segment))
        last_ring = 1 + (rings - 2) * segments
        indices.extend((bottom, last_ring + next_segment, last_ring + segment))
    normals = np.array(normals, dtype=np.float32)
    center = (np.asarray(low, dtype=np.float64) + np.asarray(high, dtype=np.float64)) / 2
    radius = (np.asarray(high, dtype=np.float64) - np.asarray(low, dtype=np.float64)) / 2
    positions = (center + normals * radius).astype(np.float32)
    indices = np.array(indices, dtype=np.int32)
    return Mesh(positions, normals, indices, (tuple(low), tuple(high)))


class Client:
    def __init__(self):
        self._socket = None
        self._registered = set()
        self._endpoint = None
        # name -> (meshId, vertices, triangles) of the mesh the caller holds. It survives
        # reconnects because the Builder tells a stale lineage from a current one by its id.
        self._held = {}

    def forget_mesh(self, name):
        """Make the next geometry request for `name` return the complete mesh."""
        self._held.pop(name.encode("utf-8"), None)

    def held_vertices(self, name):
        """Number of vertices the caller must hold for `name` to apply a delta, or 0."""
        return self._held.get(name.encode("utf-8"), (0, 0, 0))[1]

    def close(self):
        self.disconnect()

    def disconnect(self):
        self._endpoint = None
        self._drop()

    def _drop(self):
        sock, self._socket = self._socket, None
        self._registered.clear()
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    @property
    def connected(self):
        return self._socket is not None

    def connect(self, port, timeout_seconds):
        """Open a fresh connection, replacing any existing one."""
        self._endpoint = None
        self._drop()
        self._open(port, timeout_seconds)
        self._endpoint = (port, timeout_seconds)

    def _open(self, port, timeout_seconds):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout_seconds)
            sock.connect((HOST, port))
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError as error:
            sock.close()
            if isinstance(error, socket.timeout):
                raise StreamlineError("timed out connecting to StreamlineBuilder") from error
            raise StreamlineError(f"could not connect to StreamlineBuilder: {error}") from error
        self._socket = sock
        self._registered.clear()

    def request(self, mode, time_seconds, port, timeout_seconds, name, seed, step_size, steps):
        """Fetch a mesh. Reconnects if the port changed or the connection was lost or closed.

        A connection that turns out to be stale (e.g. the Builder restarted) is replaced once.
        In geometry mode the result may be a delta (see `Mesh`). The client remembers the mesh
        the caller holds; call `forget_mesh` when the caller could not apply a result.
        """
        name_bytes = name.encode("utf-8")
        if not 1 <= len(name_bytes) <= MAX_NAME_BYTES or b"\0" in name_bytes:
            raise StreamlineError("object name must contain 1 to 1024 UTF-8 bytes")
        seed = tuple(float(value) for value in seed)
        if len(seed) != 3 or not math.isfinite(time_seconds) or not all(math.isfinite(v) for v in seed):
            raise StreamlineError("time and seed must be finite")
        if not math.isfinite(step_size) or step_size == 0 or steps < 1:
            raise StreamlineError(
                "integration step size must be finite and nonzero and steps must be positive")

        return self._request_with_retry(
            port, timeout_seconds,
            lambda: self._exchange(mode, time_seconds, name_bytes, seed, step_size, steps))

    def request_collection(self, name, port, timeout_seconds):
        """Fetch all meshes and materials in a named static collection."""
        name_bytes = name.encode("utf-8")
        if not 1 <= len(name_bytes) <= MAX_NAME_BYTES or b"\0" in name_bytes:
            raise StreamlineError("collection name must contain 1 to 1024 UTF-8 bytes")
        return self._request_with_retry(
            port, timeout_seconds, lambda: self._exchange_collection(name_bytes))

    def _request_with_retry(self, port, timeout_seconds, exchange):
        if self._endpoint != (port, timeout_seconds):
            self.connect(port, timeout_seconds)
            fresh = True
        elif self._socket is None:
            self._open(port, timeout_seconds)
            fresh = True
        else:
            fresh = False

        try:
            return exchange()
        except BuilderError:
            raise
        except (StreamlineError, OSError) as error:
            self._drop()
            if fresh:
                raise self._as_streamline_error(error)

        self._open(port, timeout_seconds)
        try:
            return exchange()
        except BuilderError:
            raise
        except (StreamlineError, OSError) as error:
            self._drop()
            raise self._as_streamline_error(error)

    @staticmethod
    def _as_streamline_error(error):
        if isinstance(error, StreamlineError):
            return error
        return StreamlineError(f"socket error: {error}")

    def _exchange(self, mode, time_seconds, name_bytes, seed, step_size, steps):
        design = mode == SL_MODE_DESIGN
        request_type = _TYPE_BOUNDS if design else _TYPE_GEOMETRY_DELTA
        if design:
            self._held.pop(name_bytes, None)  # the caller replaces its mesh with the sphere
        mesh_id, known_vertices, known_triangles = self._held.get(name_bytes, (0, 0, 0))
        register = name_bytes not in self._registered
        self._socket.sendall(_REQUEST.pack(
            REQUEST_MAGIC, PROTOCOL_VERSION, request_type, 0, time_seconds, len(name_bytes),
            1 if register else 0, *(seed if register else (0.0, 0.0, 0.0)), step_size, steps,
            known_vertices, known_triangles, mesh_id))
        self._socket.sendall(name_bytes)

        (magic, version, status, response_type, vertex_count, triangle_count,
         *bounds) = _RESPONSE.unpack(self._recv(_RESPONSE.size))
        if magic != RESPONSE_MAGIC:
            raise StreamlineError("bad response magic")
        if version != PROTOCOL_VERSION:
            if status != _STATUS_OK:
                raise BuilderError(f"Builder speaks protocol version {version}, not {PROTOCOL_VERSION}")
            raise StreamlineError(f"unsupported protocol version {version}")
        response_id, flags, base_vertices, base_triangles, _ = _RESPONSE_EXTENSION.unpack(
            self._recv(_RESPONSE_EXTENSION.size))
        if status != _STATUS_OK:
            raise BuilderError(f"Builder reported error status {status}")
        if response_type != request_type:
            raise StreamlineError("response type mismatch")
        self._registered.add(name_bytes)

        low, high = tuple(bounds[:3]), tuple(bounds[3:])
        if not all(math.isfinite(v) for v in bounds) or any(a > b for a, b in zip(low, high)):
            raise StreamlineError("Builder sent invalid bounds")

        if design:
            return make_sphere(low, high)

        replace = bool(flags & _FLAG_REPLACE)
        if flags & ~_FLAG_REPLACE or response_id == 0:
            raise StreamlineError("Builder sent invalid mesh flags")
        if replace:
            if base_vertices or base_triangles:
                raise StreamlineError("Builder sent base counts with a replacement mesh")
        elif (response_id, base_vertices, base_triangles) != (mesh_id, known_vertices, known_triangles):
            # The Builder extended a mesh other than the one the caller holds.
            self._held.pop(name_bytes, None)
            raise StreamlineError("Builder extended a mesh the client does not hold")

        total_vertices = base_vertices + vertex_count
        total_triangles = base_triangles + triangle_count
        if total_vertices > MAX_VERTICES or total_triangles > MAX_TRIANGLES:
            raise StreamlineError("Builder sent a mesh larger than the allowed limit")
        if triangle_count > 0 and total_vertices == 0:
            raise StreamlineError("Builder sent triangles without vertices")

        positions = self._recv_array("<f4", vertex_count * 3)
        normals = self._recv_array("<f4", vertex_count * 3)
        indices = self._recv_array("<u4", triangle_count * 3)
        # Blender would crash on out-of-range indices, so reject them here.
        if indices.size and int(indices.max()) >= total_vertices:
            raise StreamlineError("Builder sent an out-of-range vertex index")
        self._held[name_bytes] = (response_id, total_vertices, total_triangles)
        return Mesh(positions.astype(np.float32, copy=False).reshape(-1, 3),
                    normals.astype(np.float32, copy=False).reshape(-1, 3),
                    indices.astype(np.int32), (low, high), replace, base_vertices, base_triangles)

    def _exchange_collection(self, name_bytes):
        self._socket.sendall(_REQUEST.pack(
            REQUEST_MAGIC, PROTOCOL_VERSION, _TYPE_COLLECTION, 0, 0.0, len(name_bytes),
            0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0))
        self._socket.sendall(name_bytes)
        magic, version, status, response_type, vertices, triangles, *bounds = _RESPONSE.unpack(
            self._recv(_RESPONSE.size))
        if magic != RESPONSE_MAGIC or version != PROTOCOL_VERSION:
            raise StreamlineError("invalid collection response header")
        extension = _RESPONSE_EXTENSION.unpack(self._recv(_RESPONSE_EXTENSION.size))
        if status:
            if status == 4:
                raise BuilderError(f"Collection '{name_bytes.decode('utf-8')}' was not found")
            raise BuilderError(f"Builder reported error status {status}")
        if (response_type != _TYPE_COLLECTION or vertices or triangles or any(bounds)
                or any(extension)):
            raise StreamlineError("invalid collection response header")
        count, = struct.unpack("<I", self._recv(4))
        if not 1 <= count <= 1024:
            raise StreamlineError("invalid collection mesh count")
        items = []
        seen = set()
        total_vertices = total_triangles = 0
        for _ in range(count):
            name_length, material_length, vertex_count, triangle_count, flags, *values = (
                _COLLECTION_ITEM.unpack(self._recv(_COLLECTION_ITEM.size)))
            total_vertices += vertex_count
            total_triangles += triangle_count
            if (not 1 <= name_length <= MAX_NAME_BYTES or material_length > MAX_NAME_BYTES
                    or flags not in (0, 1) or bool(material_length) != bool(flags)
                    or total_vertices > MAX_VERTICES or total_triangles > MAX_TRIANGLES
                    or not vertex_count or not triangle_count
                    or any(not math.isfinite(value) or not 0 <= value <= 1 for value in values)
                    or (not flags and any(values))):
                raise StreamlineError("invalid collection mesh header")
            try:
                name = self._recv(name_length).decode("utf-8")
                material_name = self._recv(material_length).decode("utf-8")
            except UnicodeDecodeError as error:
                raise StreamlineError("invalid collection name encoding") from error
            if "\0" in name or "\0" in material_name or name in seen:
                raise StreamlineError("invalid or duplicate collection mesh name")
            seen.add(name)
            positions = self._recv_array("<f4", vertex_count * 3).reshape(-1, 3)
            normals = self._recv_array("<f4", vertex_count * 3).reshape(-1, 3)
            indices = self._recv_array("<u4", triangle_count * 3)
            if (not np.isfinite(positions).all() or not np.isfinite(normals).all()
                    or int(indices.max()) >= vertex_count):
                raise StreamlineError("invalid collection mesh data")
            low, high = tuple(positions.min(axis=0)), tuple(positions.max(axis=0))
            mesh = Mesh(positions, normals, indices.astype(np.int32), (low, high))
            items.append(CollectionItem(name, mesh, material_name if flags else None,
                                        tuple(values) if flags else None))
        return items

    def _recv_array(self, dtype, count):
        array = np.empty(count, dtype=dtype)
        if count:
            self._recv_into(memoryview(array).cast("B"))
        return array

    def _recv(self, size):
        buffer = bytearray(size)
        self._recv_into(memoryview(buffer))
        return buffer

    def _recv_into(self, view):
        received = 0
        while received < len(view):
            try:
                count = self._socket.recv_into(view[received:received + _CHUNK])
            except socket.timeout as error:
                raise StreamlineError("receive timed out") from error
            if count == 0:
                raise StreamlineError("StreamlineBuilder closed the connection")
            received += count


_client = None


def get_client():
    global _client
    if _client is None:
        _client = Client()
    return _client


def shutdown():
    global _client
    if _client is not None:
        _client.close()
        _client = None
