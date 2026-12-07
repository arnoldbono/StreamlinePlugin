#ifndef STREAMLINE_CLIENT_H
#define STREAMLINE_CLIENT_H

/* Flat C API of the Streamline native client. The Blender add-on loads this
 * library with ctypes, so the interface must stay plain C. */

#include <stdint.h>

#ifdef _WIN32
#define SL_API __declspec(dllexport)
#else
#define SL_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef struct SlClient SlClient;

enum { SL_MODE_DESIGN = 0, SL_MODE_GEOMETRY = 1 };

SL_API uint32_t sl_protocol_version(void);

SL_API SlClient* sl_create(void);
SL_API void sl_destroy(SlClient* client);

/* All functions returning int return 0 on success and -1 on failure;
 * sl_last_error() then describes the problem. */
SL_API int sl_connect(SlClient* client, const char* host, uint16_t port, int timeout_ms);
SL_API void sl_disconnect(SlClient* client);
SL_API int sl_is_connected(const SlClient* client);

/* Requests the mesh for `time` (seconds). In SL_MODE_DESIGN the mesh is a
 * box built from the bounds reported by the Builder. */
SL_API int sl_request(SlClient* client, int mode, double time, const char* name, const double seed[3],
                      double step_size, int32_t steps);

/* Result of the last successful sl_request. Pointers stay valid until the next
 * sl_request / sl_destroy call. */
SL_API uint32_t sl_vertex_count(const SlClient* client);
SL_API uint32_t sl_triangle_count(const SlClient* client);
SL_API const float* sl_positions(const SlClient* client);   /* 3 * vertex_count   */
SL_API const float* sl_normals(const SlClient* client);     /* 3 * vertex_count   */
SL_API const uint32_t* sl_indices(const SlClient* client);  /* 3 * triangle_count */
SL_API void sl_bounds(const SlClient* client, float out_min_max[6]);

SL_API const char* sl_last_error(const SlClient* client);

#ifdef __cplusplus
}
#endif

#endif
