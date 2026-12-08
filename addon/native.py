"""ctypes binding for the native streamline_client library (see native/include/streamline_client.h)."""

import ctypes
import os

import numpy as np

SL_MODE_DESIGN = 0
SL_MODE_GEOMETRY = 1

_LIB_NAME = "streamline_client.dll"


class StreamlineError(RuntimeError):
    pass


def _load_library():
    here = os.path.dirname(os.path.abspath(__file__))
    for candidate in (os.path.join(here, "lib", _LIB_NAME), os.path.join(here, _LIB_NAME)):
        if os.path.isfile(candidate):
            lib = ctypes.CDLL(candidate)
            break
    else:
        raise StreamlineError(f"{_LIB_NAME} not found next to the add-on")

    c_float_p = ctypes.POINTER(ctypes.c_float)
    lib.sl_protocol_version.restype = ctypes.c_uint32
    if lib.sl_protocol_version() != 3:
        raise StreamlineError("The native client DLL uses an incompatible protocol; rebuild the extension")
    lib.sl_create.restype = ctypes.c_void_p
    lib.sl_destroy.argtypes = [ctypes.c_void_p]
    lib.sl_connect.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint16, ctypes.c_int]
    lib.sl_disconnect.argtypes = [ctypes.c_void_p]
    lib.sl_is_connected.argtypes = [ctypes.c_void_p]
    lib.sl_request.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_double, ctypes.c_char_p,
                               ctypes.POINTER(ctypes.c_double), ctypes.c_double, ctypes.c_int32]
    lib.sl_vertex_count.argtypes = [ctypes.c_void_p]
    lib.sl_vertex_count.restype = ctypes.c_uint32
    lib.sl_triangle_count.argtypes = [ctypes.c_void_p]
    lib.sl_triangle_count.restype = ctypes.c_uint32
    lib.sl_positions.argtypes = [ctypes.c_void_p]
    lib.sl_positions.restype = c_float_p
    lib.sl_normals.argtypes = [ctypes.c_void_p]
    lib.sl_normals.restype = c_float_p
    lib.sl_indices.argtypes = [ctypes.c_void_p]
    lib.sl_indices.restype = ctypes.POINTER(ctypes.c_uint32)
    lib.sl_bounds.argtypes = [ctypes.c_void_p, c_float_p]
    lib.sl_last_error.argtypes = [ctypes.c_void_p]
    lib.sl_last_error.restype = ctypes.c_char_p
    return lib


class Mesh:
    """Copies of the arrays received from the Builder."""

    def __init__(self, positions, normals, indices, bounds):
        self.positions = positions  # float32 (N, 3)
        self.normals = normals      # float32 (N, 3)
        self.indices = indices      # int32 (M * 3,)
        self.bounds = bounds        # (min xyz, max xyz)


class Client:
    def __init__(self):
        self._lib = _load_library()
        self._handle = self._lib.sl_create()
        if not self._handle:
            raise StreamlineError("could not create native client")
        self._endpoint = None

    def close(self):
        if self._handle:
            self._lib.sl_destroy(self._handle)
            self._handle = None

    def disconnect(self):
        self._endpoint = None
        self._lib.sl_disconnect(self._handle)

    def connect(self, port, timeout_seconds):
        """Open a fresh connection, replacing any existing one."""
        self._endpoint = None
        self._lib.sl_disconnect(self._handle)
        if self._lib.sl_connect(self._handle, b"127.0.0.1", port, int(timeout_seconds * 1000)) != 0:
            raise StreamlineError(self._error())
        self._endpoint = (port, timeout_seconds)

    @property
    def connected(self):
        return bool(self._lib.sl_is_connected(self._handle))

    def _error(self):
        return self._lib.sl_last_error(self._handle).decode("utf-8", "replace")

    def request(self, mode, time_seconds, port, timeout_seconds, name, seed, step_size, steps):
        """Fetch a mesh. Reconnects if the port changed or the connection was lost or closed."""
        if self._endpoint != (port, timeout_seconds) or not self.connected:
            self.connect(port, timeout_seconds)
        seed_array = (ctypes.c_double * 3)(*seed)
        if self._lib.sl_request(self._handle, mode, time_seconds, name.encode("utf-8"),
                                seed_array, step_size, steps) != 0:
            raise StreamlineError(self._error())
        return self._read_mesh()

    def _read_mesh(self):
        lib, h = self._lib, self._handle
        n_vert = lib.sl_vertex_count(h)
        n_tri = lib.sl_triangle_count(h)
        bounds = (ctypes.c_float * 6)()
        lib.sl_bounds(h, bounds)
        bounds = (tuple(bounds[0:3]), tuple(bounds[3:6]))
        if n_vert == 0:
            empty = np.zeros((0, 3), dtype=np.float32)
            return Mesh(empty, empty, np.zeros(0, dtype=np.int32), bounds)

        # The native buffers are only valid until the next request, so copy them.
        positions = np.ctypeslib.as_array(lib.sl_positions(h), shape=(n_vert * 3,)).reshape(-1, 3).copy()
        normals = np.ctypeslib.as_array(lib.sl_normals(h), shape=(n_vert * 3,)).reshape(-1, 3).copy()
        indices = np.ctypeslib.as_array(lib.sl_indices(h), shape=(n_tri * 3,)).astype(np.int32)
        return Mesh(positions, normals, indices, bounds)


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
