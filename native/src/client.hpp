#pragma once

#include <cstdint>
#include <stdexcept>
#include <string>
#include <unordered_set>
#include <vector>

#include "protocol.hpp"
#include "tcp_socket.hpp"

namespace streamline {

// Indexed triangle mesh with one normal per vertex, ready to hand to Blender.
struct Mesh {
    std::vector<float> positions;       // 3 floats per vertex
    std::vector<float> normals;         // 3 floats per vertex
    std::vector<std::uint32_t> indices; // 3 indices per triangle
    float boundsMin[3] = {0, 0, 0};
    float boundsMax[3] = {0, 0, 0};
};

enum class Mode {
    Design = 0,    // request bounds only, expose them as a box mesh
    Geometry = 1,  // request the full mesh
};

// Error reported by the Builder itself (connection stays usable).
struct BuilderError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

// Flat-shaded box with 24 vertices / 12 triangles.
Mesh make_box(const float min[3], const float max[3]);

class Client {
public:
    void connect(const std::string& host, std::uint16_t port, int timeout_ms);
    void disconnect() noexcept { socket_.close(); registered_.clear(); }
    bool connected() const noexcept { return socket_.is_open(); }

    // Sends one request and replaces mesh(). Reconnects once if a previously
    // established connection turns out to be stale.
    void request(Mode mode, double time, const std::string& name, const double seed[3],
                 double step_size, std::int32_t steps);
    const Mesh& mesh() const noexcept { return mesh_; }

private:
    void exchange(Mode mode, double time, const std::string& name, const double seed[3],
                  double step_size, std::int32_t steps);

    TcpSocket socket_;
    std::string host_ = "127.0.0.1";
    std::uint16_t port_ = 0;
    int timeout_ms_ = 10000;
    bool has_endpoint_ = false;
    std::unordered_set<std::string> registered_;
    Mesh mesh_;
};

}  // namespace streamline
