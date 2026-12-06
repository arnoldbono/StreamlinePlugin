#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

namespace streamline {

// Minimal blocking TCP client socket. All failures throw std::runtime_error.
class TcpSocket {
public:
    TcpSocket() = default;
    ~TcpSocket() { close(); }
    TcpSocket(const TcpSocket&) = delete;
    TcpSocket& operator=(const TcpSocket&) = delete;

    // `host` must be an IPv4 literal or "localhost". `timeout_ms` bounds the
    // connect as well as every later send/recv.
    void connect(const std::string& host, std::uint16_t port, int timeout_ms);
    void send_all(const void* data, std::size_t size);
    void recv_all(void* data, std::size_t size);
    void close() noexcept;
    bool is_open() const noexcept { return handle_ != -1; }

private:
    std::intptr_t handle_ = -1;
};

}  // namespace streamline
