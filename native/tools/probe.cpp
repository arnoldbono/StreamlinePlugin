// Command line smoke test: probe.exe [port] [design|geometry] [time-seconds]
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "streamline_client.h"

int main(int argc, char** argv) {
    const unsigned short port = argc > 1 ? static_cast<unsigned short>(std::atoi(argv[1])) : 48750;
    const int mode = (argc > 2 && std::strcmp(argv[2], "design") == 0) ? SL_MODE_DESIGN : SL_MODE_GEOMETRY;
    const double time = argc > 3 ? std::atof(argv[3]) : 0.0;
    const double seed[3] = {0.1, 0.1, 1.0};

    SlClient* client = sl_create();
    if (sl_connect(client, "127.0.0.1", port, 60000) != 0 ||
        sl_request(client, mode, time, "Probe", seed, 0.01, 100) != 0) {
        std::fprintf(stderr, "failed: %s\n", sl_last_error(client));
        sl_destroy(client);
        return 1;
    }
    float b[6];
    sl_bounds(client, b);
    std::printf("vertices=%u triangles=%u bounds=(%g %g %g)-(%g %g %g)\n", sl_vertex_count(client),
                sl_triangle_count(client), b[0], b[1], b[2], b[3], b[4], b[5]);
    sl_destroy(client);
    return 0;
}
