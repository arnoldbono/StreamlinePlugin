#include "client.hpp"

#include <cmath>

namespace streamline {

Mesh make_box(const float lo[3], const float hi[3]) {
    const float x0 = lo[0], y0 = lo[1], z0 = lo[2];
    const float x1 = hi[0], y1 = hi[1], z1 = hi[2];

    // Corners are listed counter-clockwise when seen from outside the box.
    struct Face {
        float normal[3];
        float corners[4][3];
    };
    const Face faces[6] = {
        {{1, 0, 0}, {{x1, y0, z0}, {x1, y1, z0}, {x1, y1, z1}, {x1, y0, z1}}},
        {{-1, 0, 0}, {{x0, y0, z0}, {x0, y0, z1}, {x0, y1, z1}, {x0, y1, z0}}},
        {{0, 1, 0}, {{x0, y1, z0}, {x0, y1, z1}, {x1, y1, z1}, {x1, y1, z0}}},
        {{0, -1, 0}, {{x0, y0, z0}, {x1, y0, z0}, {x1, y0, z1}, {x0, y0, z1}}},
        {{0, 0, 1}, {{x0, y0, z1}, {x1, y0, z1}, {x1, y1, z1}, {x0, y1, z1}}},
        {{0, 0, -1}, {{x0, y0, z0}, {x0, y1, z0}, {x1, y1, z0}, {x1, y0, z0}}},
    };

    Mesh box;
    box.positions.reserve(72);
    box.normals.reserve(72);
    box.indices.reserve(36);
    for (std::uint32_t f = 0; f < 6; ++f) {
        for (const auto& corner : faces[f].corners) {
            box.positions.insert(box.positions.end(), corner, corner + 3);
            box.normals.insert(box.normals.end(), faces[f].normal, faces[f].normal + 3);
        }
        const std::uint32_t b = f * 4;
        for (std::uint32_t i : {b, b + 1, b + 2, b, b + 2, b + 3}) box.indices.push_back(i);
    }
    for (int i = 0; i < 3; ++i) {
        box.boundsMin[i] = lo[i];
        box.boundsMax[i] = hi[i];
    }
    return box;
}

void Client::connect(const std::string& host, std::uint16_t port, int timeout_ms) {
    registered_.clear();
    host_ = host;
    port_ = port;
    timeout_ms_ = timeout_ms;
    has_endpoint_ = true;
    socket_.connect(host_, port_, timeout_ms_);
}

void Client::request(Mode mode, double time, const std::string& name, const double seed[3],
                     double step_size, std::int32_t steps) {
    if (!has_endpoint_) throw std::runtime_error("connect() has not been called");
    if (name.empty() || name.size() > 1024 || name.find('\0') != std::string::npos)
        throw std::runtime_error("object name must contain 1 to 1024 UTF-8 bytes");
    if (!std::isfinite(time) || !seed || !std::isfinite(seed[0]) || !std::isfinite(seed[1]) ||
        !std::isfinite(seed[2])) throw std::runtime_error("time and seed must be finite");
    if (!std::isfinite(step_size) || step_size == 0 || steps < 1)
        throw std::runtime_error("integration step size must be finite and nonzero and steps must be positive");

    bool fresh = false;
    if (!socket_.is_open()) {
        socket_.connect(host_, port_, timeout_ms_);
        registered_.clear();
        fresh = true;
    }
    try {
        exchange(mode, time, name, seed, step_size, steps);
        return;
    } catch (const BuilderError&) {
        throw;
    } catch (const std::exception&) {
        socket_.close();
        registered_.clear();
        if (fresh) throw;
    }
    // The old connection was stale (e.g. Builder restarted): retry once.
    socket_.connect(host_, port_, timeout_ms_);
    try {
        exchange(mode, time, name, seed, step_size, steps);
    } catch (const BuilderError&) {
        throw;
    } catch (const std::exception&) {
        socket_.close();
        registered_.clear();
        throw;
    }
}

void Client::exchange(Mode mode, double time, const std::string& name, const double seed[3],
                      double step_size, std::int32_t steps) {
    RequestHeader request{};
    request.magic = kRequestMagic;
    request.version = kProtocolVersion;
    request.type = static_cast<std::uint32_t>(mode == Mode::Design ? RequestType::Bounds
                                                                   : RequestType::Geometry);
    request.reserved = 0;
    request.time = time;
    request.nameBytes = static_cast<std::uint32_t>(name.size());
    request.flags = registered_.count(name) == 0 ? 1 : 0;
    if (request.flags) for (int i = 0; i < 3; ++i) request.seed[i] = seed[i];
    request.stepSize = step_size;
    request.steps = static_cast<std::uint32_t>(steps);
    socket_.send_all(&request, sizeof(request));
    socket_.send_all(name.data(), name.size());

    ResponseHeader header{};
    socket_.recv_all(&header, sizeof(header));
    if (header.magic != kResponseMagic) throw std::runtime_error("bad response magic");
    if (header.version != kProtocolVersion)
        throw std::runtime_error("unsupported protocol version " + std::to_string(header.version));
    if (header.status != static_cast<std::uint32_t>(Status::Ok))
        throw BuilderError("Builder reported error status " + std::to_string(header.status));
    if (header.type != request.type) throw std::runtime_error("response type mismatch");
    registered_.insert(name);

    for (int i = 0; i < 3; ++i) {
        if (!std::isfinite(header.boundsMin[i]) || !std::isfinite(header.boundsMax[i]) ||
            header.boundsMin[i] > header.boundsMax[i])
            throw std::runtime_error("Builder sent invalid bounds");
    }

    if (mode == Mode::Design) {
        mesh_ = make_box(header.boundsMin, header.boundsMax);
        return;
    }

    if (header.vertexCount > kMaxVertices || header.triangleCount > kMaxTriangles)
        throw std::runtime_error("Builder sent a mesh larger than the allowed limit");
    if (header.triangleCount > 0 && header.vertexCount == 0)
        throw std::runtime_error("Builder sent triangles without vertices");

    Mesh incoming;
    incoming.positions.resize(std::size_t(header.vertexCount) * 3);
    incoming.normals.resize(std::size_t(header.vertexCount) * 3);
    incoming.indices.resize(std::size_t(header.triangleCount) * 3);
    if (!incoming.positions.empty()) {
        socket_.recv_all(incoming.positions.data(), incoming.positions.size() * sizeof(float));
        socket_.recv_all(incoming.normals.data(), incoming.normals.size() * sizeof(float));
    }
    if (!incoming.indices.empty())
        socket_.recv_all(incoming.indices.data(), incoming.indices.size() * sizeof(std::uint32_t));

    // Blender would crash on out-of-range indices, so reject them here.
    for (std::uint32_t index : incoming.indices)
        if (index >= header.vertexCount) throw std::runtime_error("Builder sent an out-of-range vertex index");

    for (int i = 0; i < 3; ++i) {
        incoming.boundsMin[i] = header.boundsMin[i];
        incoming.boundsMax[i] = header.boundsMax[i];
    }
    mesh_ = std::move(incoming);
}

}  // namespace streamline
