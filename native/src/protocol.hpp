#pragma once
// Wire protocol shared with StreamlineBuilder. See docs/PROTOCOL.md.
// All integers/floats are little-endian (x64 hosts only).

#include <cstdint>

namespace streamline {

constexpr std::uint32_t kProtocolVersion = 3;
constexpr std::uint32_t kRequestMagic = 0x51524C53;   // bytes "SLRQ"
constexpr std::uint32_t kResponseMagic = 0x53524C53;  // bytes "SLRS"

// Sanity limits so a corrupt header can never trigger a huge allocation.
constexpr std::uint32_t kMaxVertices = 50'000'000;
constexpr std::uint32_t kMaxTriangles = 100'000'000;

enum class RequestType : std::uint32_t {
    Geometry = 1,  // full triangle mesh with per-vertex normals
    Bounds = 2,    // axis aligned bounding box only (design mode)
};

enum class Status : std::uint32_t {
    Ok = 0,
    BadRequest = 1,
    Unsupported = 2,
    InternalError = 3,
};

#pragma pack(push, 1)
struct RequestHeader {
    std::uint32_t magic;
    std::uint32_t version;
    std::uint32_t type;
    std::uint32_t reserved;
    double time;  // seconds
    std::uint32_t nameBytes;
    std::uint32_t flags;
    double seed[3];
    double stepSize;
    std::uint32_t steps;
};

struct ResponseHeader {
    std::uint32_t magic;
    std::uint32_t version;
    std::uint32_t status;
    std::uint32_t type;
    std::uint32_t vertexCount;
    std::uint32_t triangleCount;
    float boundsMin[3];
    float boundsMax[3];
};
#pragma pack(pop)

static_assert(sizeof(RequestHeader) == 68, "RequestHeader must be 68 bytes");
static_assert(sizeof(ResponseHeader) == 48, "ResponseHeader must be 48 bytes");

}  // namespace streamline
