#include "streamline_client.h"

#include <exception>
#include <string>

#include "client.hpp"

struct SlClient {
    streamline::Client client;
    std::string error;
};

namespace {

template <typename F>
int guarded(SlClient* c, F&& fn) {
    if (!c) return -1;
    try {
        fn();
        c->error.clear();
        return 0;
    } catch (const std::exception& e) {
        c->error = e.what();
    } catch (...) {
        c->error = "unknown error";
    }
    return -1;
}

}  // namespace

extern "C" {

uint32_t sl_protocol_version(void) { return streamline::kProtocolVersion; }

SlClient* sl_create(void) {
    try {
        return new SlClient();
    } catch (...) {
        return nullptr;
    }
}

void sl_destroy(SlClient* c) { delete c; }

int sl_connect(SlClient* c, const char* host, uint16_t port, int timeout_ms) {
    return guarded(c, [&] { c->client.connect(host ? host : "127.0.0.1", port, timeout_ms); });
}

void sl_disconnect(SlClient* c) {
    if (c) c->client.disconnect();
}

int sl_is_connected(const SlClient* c) { return c && c->client.connected() ? 1 : 0; }

int sl_request(SlClient* c, int mode, double time, const char* name, const double seed[3],
               double step_size, int32_t steps) {
    return guarded(c, [&] {
        if (!name || !seed) throw std::invalid_argument("name and seed are required");
        c->client.request(mode == SL_MODE_DESIGN ? streamline::Mode::Design : streamline::Mode::Geometry,
                          time, name, seed, step_size, steps);
    });
}

uint32_t sl_vertex_count(const SlClient* c) {
    return c ? static_cast<uint32_t>(c->client.mesh().positions.size() / 3) : 0;
}

uint32_t sl_triangle_count(const SlClient* c) {
    return c ? static_cast<uint32_t>(c->client.mesh().indices.size() / 3) : 0;
}

const float* sl_positions(const SlClient* c) { return c ? c->client.mesh().positions.data() : nullptr; }
const float* sl_normals(const SlClient* c) { return c ? c->client.mesh().normals.data() : nullptr; }
const uint32_t* sl_indices(const SlClient* c) { return c ? c->client.mesh().indices.data() : nullptr; }

void sl_bounds(const SlClient* c, float out[6]) {
    if (!c || !out) return;
    for (int i = 0; i < 3; ++i) {
        out[i] = c->client.mesh().boundsMin[i];
        out[3 + i] = c->client.mesh().boundsMax[i];
    }
}

const char* sl_last_error(const SlClient* c) { return c ? c->error.c_str() : "null client"; }

}  // extern "C"
