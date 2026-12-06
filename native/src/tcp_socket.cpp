#include "tcp_socket.hpp"

#include <algorithm>
#include <stdexcept>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include <cerrno>
#endif

namespace streamline {
namespace {

#ifdef _WIN32
using sock_t = SOCKET;
const sock_t kInvalid = INVALID_SOCKET;
int last_error() { return WSAGetLastError(); }
void close_sock(sock_t s) { closesocket(s); }

void ensure_network_initialised() {
    // Intentionally never calls WSACleanup: it would run during DLL unload.
    static const bool ok = [] {
        WSADATA data;
        return WSAStartup(MAKEWORD(2, 2), &data) == 0;
    }();
    if (!ok) throw std::runtime_error("WSAStartup failed");
}

void set_blocking(sock_t s, bool blocking) {
    u_long mode = blocking ? 0 : 1;
    ioctlsocket(s, FIONBIO, &mode);
}

bool in_progress(int err) { return err == WSAEWOULDBLOCK; }

void set_timeouts(sock_t s, int ms) {
    DWORD value = static_cast<DWORD>(ms);
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&value), sizeof(value));
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&value), sizeof(value));
}
#else
using sock_t = int;
const sock_t kInvalid = -1;
int last_error() { return errno; }
void close_sock(sock_t s) { ::close(s); }
void ensure_network_initialised() {}

void set_blocking(sock_t s, bool blocking) {
    int flags = fcntl(s, F_GETFL, 0);
    fcntl(s, F_SETFL, blocking ? (flags & ~O_NONBLOCK) : (flags | O_NONBLOCK));
}

bool in_progress(int err) { return err == EINPROGRESS; }

void set_timeouts(sock_t s, int ms) {
    timeval tv{ms / 1000, (ms % 1000) * 1000};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
}
#endif

sock_t to_sock(std::intptr_t h) { return static_cast<sock_t>(h); }

std::string describe(const char* what, int err) {
    return std::string(what) + " (socket error " + std::to_string(err) + ")";
}

}  // namespace

void TcpSocket::connect(const std::string& host, std::uint16_t port, int timeout_ms) {
    close();
    ensure_network_initialised();

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    const std::string ip = (host == "localhost") ? "127.0.0.1" : host;
    if (inet_pton(AF_INET, ip.c_str(), &addr.sin_addr) != 1)
        throw std::runtime_error("invalid IPv4 address: " + host);

    sock_t s = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == kInvalid) throw std::runtime_error(describe("socket() failed", last_error()));

    const int one = 1;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&one), sizeof(one));

    set_blocking(s, false);
    int rc = ::connect(s, reinterpret_cast<sockaddr*>(&addr), sizeof(addr));
    if (rc != 0 && !in_progress(last_error())) {
        int err = last_error();
        close_sock(s);
        throw std::runtime_error(describe("could not connect to StreamlineBuilder", err));
    }
    if (rc != 0) {
        fd_set writable, failed;
        FD_ZERO(&writable);
        FD_ZERO(&failed);
        FD_SET(s, &writable);
        FD_SET(s, &failed);
        timeval tv{timeout_ms / 1000, (timeout_ms % 1000) * 1000};
        int ready = ::select(static_cast<int>(s) + 1, nullptr, &writable, &failed, &tv);
        int so_error = 0;
        socklen_t len = sizeof(so_error);
        if (ready > 0)
            getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&so_error), &len);
        if (ready <= 0 || FD_ISSET(s, &failed) || so_error != 0) {
            close_sock(s);
            throw std::runtime_error(ready == 0
                ? "timed out connecting to StreamlineBuilder"
                : describe("could not connect to StreamlineBuilder", so_error));
        }
    }
    set_blocking(s, true);
    set_timeouts(s, timeout_ms);
    handle_ = static_cast<std::intptr_t>(s);
}

void TcpSocket::send_all(const void* data, std::size_t size) {
    if (!is_open()) throw std::runtime_error("not connected");
    const char* p = static_cast<const char*>(data);
    while (size > 0) {
        const int chunk = static_cast<int>(std::min<std::size_t>(size, 1u << 20));
#ifdef _WIN32
        const int n = ::send(to_sock(handle_), p, chunk, 0);
#else
        const int n = static_cast<int>(::send(to_sock(handle_), p, chunk, MSG_NOSIGNAL));
#endif
        if (n <= 0) throw std::runtime_error(describe("send failed", last_error()));
        p += n;
        size -= static_cast<std::size_t>(n);
    }
}

void TcpSocket::recv_all(void* data, std::size_t size) {
    if (!is_open()) throw std::runtime_error("not connected");
    char* p = static_cast<char*>(data);
    while (size > 0) {
        const int chunk = static_cast<int>(std::min<std::size_t>(size, 1u << 20));
        const int n = static_cast<int>(::recv(to_sock(handle_), p, chunk, 0));
        if (n == 0) throw std::runtime_error("StreamlineBuilder closed the connection");
        if (n < 0) throw std::runtime_error(describe("receive failed or timed out", last_error()));
        p += n;
        size -= static_cast<std::size_t>(n);
    }
}

void TcpSocket::close() noexcept {
    if (handle_ != -1) {
        close_sock(to_sock(handle_));
        handle_ = -1;
    }
}

}  // namespace streamline
