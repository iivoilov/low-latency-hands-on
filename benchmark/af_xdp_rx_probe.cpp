// Receive-only native AF_XDP check. No hardware latency is inferred from descriptors.
#include "low_latency/pitch.hpp"
#include "rx_benchmark.hpp"
#include <bpf/bpf.h>
#include <bpf/libbpf.h>
#include <xdp/xsk.h>
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <linux/if_link.h>
#include <net/if.h>
#include <poll.h>
#include <pthread.h>
#include <sys/socket.h>
#include <unistd.h>
#include <fcntl.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <fstream>
#include <vector>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <system_error>
#include <thread>

namespace {
volatile std::sig_atomic_t stopped = 0;
void stop(int) { stopped = 1; }
void check(int code, const char* stage) {
    if (code < 0) { throw std::system_error(-code, std::generic_category(), stage); }
}
struct Session {
    bpf_object* object = nullptr;
    xsk_umem* umem = nullptr;
    xsk_socket* socket = nullptr;
    void* memory = nullptr;
    int membership = -1, program = -1;
    unsigned index = 0;
    bool attached = false;
    void detach() {
        if (attached) {
            bpf_xdp_attach_opts options{}; options.sz = sizeof(options); options.old_prog_fd = program;
            check(bpf_xdp_detach(static_cast<int>(index), XDP_FLAGS_DRV_MODE, &options), "detach own XDP program");
            attached = false;
        }
    }
    ~Session() {
        if (attached) {
            try { detach(); } catch (const std::exception& e) { std::cerr << e.what() << '\n'; }
        }
        if (object) { bpf_object__close(object); }
        if (socket) { xsk_socket__delete(socket); }
        if (umem) { xsk_umem__delete(umem); }
        std::free(memory);
        if (membership >= 0) { close(membership); }
    }
};
int run(int argc, char** argv) {
    std::signal(SIGINT, stop); std::signal(SIGTERM, stop);
    if (argc < 7) {
        std::cerr << "af_xdp_rx_probe IFNAME IPv4 QUEUE PACKETS BPF_OBJECT RX_CPU [PHC OUTPUT_PREFIX CALIBRATION_CPU] [--wakeup always|need] [--frames N] [--batch N] [--xdp-timing] [--release-file PATH]\nLab group 239.255.0.1, UDP 30001. Forces zero-copy.\n";
        return 2;
    }
    const auto queue_number = std::stoull(argv[3]), cpu = std::stoull(argv[6]);
    const auto expected_packets = std::stoull(argv[4]);
    if (queue_number >= 64 || cpu >= CPU_SETSIZE || expected_packets == 0 || expected_packets > 20'000'000) { throw std::runtime_error("Invalid limits"); }
    const auto queue = static_cast<std::uint32_t>(queue_number);
    const bool capturing = argc >= 10 && std::string(argv[7]).rfind("--", 0) != 0;
    std::string wakeup = "need";
    std::uint32_t entries = 4096, batch_size = 1;
    bool xdp_timing = false;
    std::string release_file;
    for (int i = capturing ? 10 : 7; i < argc; ++i) {
        const std::string option = argv[i];
        if (option == "--xdp-timing") { xdp_timing = true; continue; }
        if (i + 1 == argc) { throw std::runtime_error("Missing option value"); }
        const std::string value = argv[++i];
        if (option == "--wakeup") { wakeup = value; }
        else if (option == "--release-file") { release_file = value; }
        else if (option == "--frames" || option == "--batch") {
            const auto number = std::stoull(value);
            if (option == "--frames") {
                if (number < 1024 || number > 65536 || (number & (number - 1))) { throw std::runtime_error("Frames must be a power of two in 1024..65536"); }
                entries = static_cast<std::uint32_t>(number);
            } else {
                if (!number || number > 32) { throw std::runtime_error("Batch must be in 1..32"); }
                batch_size = static_cast<std::uint32_t>(number);
            }
        } else { throw std::runtime_error("Unknown option: " + option); }
    }
    if (wakeup != "always" && wakeup != "need") { throw std::runtime_error("Wakeup must be always or need"); }
    if (xdp_timing && !capturing) { throw std::runtime_error("XDP timing requires capture output"); }
    if (!release_file.empty() && std::filesystem::exists(release_file)) { throw std::runtime_error("Release file already exists"); }
    struct XdpStamp { std::uint64_t hardware, xdp, user; std::uint32_t sequence, queue, cpu; };
    std::vector<XdpStamp> xdp_stamps;
    if (xdp_timing) {
        if (std::filesystem::exists(std::string(argv[8]) + "-xdp.csv")) { throw std::runtime_error("XDP timing output already exists"); }
        xdp_stamps.reserve(expected_packets);
    }
    Session s;
    s.index = if_nametoindex(argv[1]);
    if (!s.index) { throw std::runtime_error("Unknown interface"); }
    for (auto mode : {XDP_FLAGS_SKB_MODE, XDP_FLAGS_DRV_MODE, XDP_FLAGS_HW_MODE}) {
        std::uint32_t id = 0;
        check(bpf_xdp_query_id(static_cast<int>(s.index), static_cast<int>(mode), &id), "query XDP");
        if (id) { throw std::runtime_error("Existing XDP attachment; refusing to replace it"); }
    }
    constexpr std::uint32_t chunk = 4096;
    const int allocation = posix_memalign(&s.memory, chunk, std::size_t{entries} * chunk);
    if (allocation) { throw std::system_error(allocation, std::generic_category(), "UMEM allocation"); }
    std::memset(s.memory, 0, std::size_t{entries} * chunk);
    xsk_ring_prod fill{}; xsk_ring_cons completion{}, rx{};
    xsk_umem_config uc{}; uc.fill_size = entries; uc.comp_size = entries; uc.frame_size = chunk;
    check(xsk_umem__create(&s.umem, s.memory, std::size_t{entries} * chunk, &fill, &completion, &uc), "UMEM create");
    xsk_socket_config sc{}; sc.rx_size = entries; sc.tx_size = entries;
    sc.libbpf_flags = XSK_LIBBPF_FLAGS__INHIBIT_PROG_LOAD;
    sc.xdp_flags = XDP_FLAGS_DRV_MODE;
    sc.bind_flags = XDP_ZEROCOPY | XDP_USE_NEED_WAKEUP;
    check(xsk_socket__create(&s.socket, argv[1], queue, s.umem, &rx, nullptr, &sc), "zero-copy socket");
    xdp_options options{}; socklen_t size = sizeof(options);
    if (getsockopt(xsk_socket__fd(s.socket), SOL_XDP, XDP_OPTIONS, &options, &size) ||
        !(options.flags & XDP_OPTIONS_ZEROCOPY)) { throw std::runtime_error("Zero-copy mode not confirmed"); }
    std::uint32_t fill_index = 0;
    if (xsk_ring_prod__reserve(&fill, entries, &fill_index) != entries) { throw std::runtime_error("Initial fill ring"); }
    for (std::uint32_t i = 0; i < entries; ++i) { *xsk_ring_prod__fill_addr(&fill, fill_index + i) = std::uint64_t{i} * chunk; }
    xsk_ring_prod__submit(&fill, entries);
    s.object = bpf_object__open_file(argv[5], nullptr);
    if (const auto error = libbpf_get_error(s.object)) { s.object = nullptr; check(static_cast<int>(error), "BPF open"); }
    auto* program = bpf_object__find_program_by_name(s.object, "lab_redirect");
    if (!program) { throw std::runtime_error("Missing BPF program"); }
    bpf_program__set_ifindex(program, s.index);
    check(bpf_program__set_flags(program, BPF_F_XDP_DEV_BOUND_ONLY), "Device-bound metadata flags");
    check(bpf_object__load(s.object), "BPF load");
    s.program = bpf_program__fd(program);
    const int map = bpf_object__find_map_fd_by_name(s.object, "xsks"), fd = xsk_socket__fd(s.socket);
    if (bpf_map_update_elem(map, &queue, &fd, BPF_ANY)) { throw std::runtime_error("XSK map update"); }
    check(bpf_xdp_attach(static_cast<int>(s.index), s.program,
                        XDP_FLAGS_DRV_MODE | XDP_FLAGS_UPDATE_IF_NOEXIST, nullptr), "native XDP attach");
    s.attached = true;
    // ixgbe resets its link while changing XDP mode. Keep this outside reception.
    std::this_thread::sleep_for(std::chrono::seconds(5));
    // Join after the mode change: link/DHCP reactivation can discard an
    // earlier membership and its IGMP report. Wait for the selected address.
    in_addr selected{};
    if (inet_pton(AF_INET, argv[2], &selected) != 1) { throw std::runtime_error("Invalid IPv4"); }
    const auto setup_deadline = std::chrono::steady_clock::now() + std::chrono::seconds(45);
    for (;;) {
        ifaddrs* addresses = nullptr;
        if (getifaddrs(&addresses)) { throw std::system_error(errno, std::generic_category(), "Interface addresses"); }
        bool ready = false;
        for (auto* address = addresses; address; address = address->ifa_next) {
            if (address->ifa_addr && address->ifa_addr->sa_family == AF_INET &&
                std::strcmp(address->ifa_name, argv[1]) == 0 && (address->ifa_flags & IFF_RUNNING)) {
                ready |= reinterpret_cast<const sockaddr_in*>(address->ifa_addr)->sin_addr.s_addr == selected.s_addr;
            }
        }
        freeifaddrs(addresses);
        if (ready) { break; }
        if (stopped || std::chrono::steady_clock::now() >= setup_deadline) { throw std::runtime_error("Interface/address did not recover after XDP attach"); }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    s.membership = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (s.membership < 0) { throw std::runtime_error("Multicast socket"); }
    ip_mreq membership{};
    if (inet_pton(AF_INET, "239.255.0.1", &membership.imr_multiaddr) != 1 ||
        inet_pton(AF_INET, argv[2], &membership.imr_interface) != 1) { throw std::runtime_error("Invalid IPv4"); }
    if (setsockopt(s.membership, IPPROTO_IP, IP_ADD_MEMBERSHIP, &membership, sizeof(membership))) {
        throw std::system_error(errno, std::generic_category(), "multicast membership");
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    cpu_set_t cpus; CPU_ZERO(&cpus); CPU_SET(cpu, &cpus);
    const int affinity = pthread_setaffinity_np(pthread_self(), sizeof(cpus), &cpus);
    if (affinity) { throw std::system_error(affinity, std::generic_category(), "RX affinity"); }
    struct ClockFd { int fd = -1; ~ClockFd() { if (fd >= 0) { close(fd); } } } clock_fd;
    std::unique_ptr<RxClockCapture> capture;
    if (capturing) {
        const auto calibration_cpu = std::stoul(argv[9]);
        if (calibration_cpu >= CPU_SETSIZE) { throw std::runtime_error("Invalid calibration CPU"); }
        clock_fd.fd = open(argv[7], O_RDONLY);
        if (clock_fd.fd < 0) { throw std::system_error(errno, std::generic_category(), "PHC open"); }
        const auto clock = static_cast<clockid_t>((~static_cast<unsigned>(clock_fd.fd) << 3) | 3);
        capture = std::make_unique<RxClockCapture>(argv[8], "PHC nanoseconds", expected_packets,
                    static_cast<unsigned>(cpu), static_cast<unsigned>(calibration_cpu), [clock] { return rx_clock_now(clock); });
    }
    std::uint64_t packets = 0, messages = 0, sequence_errors = 0, trailer_bytes = 0;
    std::uint64_t hardware_timestamps = 0, timestamp_unsupported = 0, timestamp_enodata = 0, timestamp_other_errors = 0;
    std::uint32_t expected_sequence = 1;
    std::uint64_t empty_peeks = 0, poll_calls = 0, required_wakeups = 0;
    std::uint32_t max_rx_pending = 0, min_fill_available = entries;
    RxCpuUsage cpu_usage;
    std::string error;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(70);
    std::cout << "READY port=30001 zerocopy=1 queue=" << queue << std::endl;
    try {
        while (!stopped && packets < expected_packets && std::chrono::steady_clock::now() < deadline) {
            std::uint32_t index = 0;
            const auto count = xsk_ring_cons__peek(&rx, batch_size, &index);
            const auto endpoint = capture && count ? rx_clock_now() : 0;
            const auto real = capture && count ? rx_clock_now(CLOCK_REALTIME) : 0;
            const auto after_real = capture && count ? rx_clock_now() : 0;
            if (!count) {
                ++empty_peeks;
                const bool needed = xsk_ring_prod__needs_wakeup(&fill);
                required_wakeups += needed;
                if (wakeup == "always" || needed) {
                    pollfd p{fd, POLLIN, 0}; ++poll_calls;
                    if (poll(&p, 1, 0) < 0 && errno != EINTR) { throw std::runtime_error("poll"); }
                }
                continue;
            }
            max_rx_pending = std::max(max_rx_pending, __atomic_load_n(rx.producer, __ATOMIC_ACQUIRE) -
                                                     __atomic_load_n(rx.consumer, __ATOMIC_RELAXED));
            min_fill_available = std::min(min_fill_available, __atomic_load_n(fill.producer, __ATOMIC_RELAXED) -
                                                            __atomic_load_n(fill.consumer, __ATOMIC_ACQUIRE));
            std::array<std::uint64_t, 32> recycle{};
            for (std::uint32_t n = 0; n < count; ++n) {
                const auto descriptor = *xsk_ring_cons__rx_desc(&rx, index + n);
                const auto address = xsk_umem__extract_addr(descriptor.addr);
                if (address > std::size_t{entries} * chunk || descriptor.len > std::size_t{entries} * chunk - address) {
                    throw std::runtime_error("Invalid RX descriptor");
                }
                auto* bytes = static_cast<const std::uint8_t*>(xsk_umem__get_data(s.memory, address));
                struct Metadata { std::uint64_t timestamp; std::int32_t status; std::uint32_t magic; } metadata{};
                static_assert(sizeof(Metadata) == 16);
                const auto metadata_size = xdp_timing ? std::size_t{32} : sizeof(metadata);
                if (address < metadata_size) { throw std::runtime_error("No metadata headroom"); }
                std::memcpy(&metadata, bytes - metadata_size, sizeof(metadata));
                if (metadata.magic != (xdp_timing ? 0x58534b32u : 0x58534b31u)) { throw std::runtime_error("Missing XDP metadata"); }
                if (metadata.status == 0 && metadata.timestamp) { ++hardware_timestamps; }
                else if (metadata.status == -EOPNOTSUPP) { ++timestamp_unsupported; }
                else if (metadata.status == -ENODATA) { ++timestamp_enodata; }
                else { ++timestamp_other_errors; }
                if (descriptor.len < 42 || bytes[14] != 0x45 || bytes[23] != 17) { throw std::runtime_error("Unexpected frame"); }
                const auto ip_length = (unsigned{bytes[16]} << 8) | bytes[17];
                const auto udp_length = (unsigned{bytes[38]} << 8) | bytes[39];
                if (ip_length < 28 || ip_length + 14 > descriptor.len || udp_length < 16 || udp_length != ip_length - 20) {
                    throw std::runtime_error("Invalid IP/UDP lengths");
                }
                const std::span<const std::uint8_t> payload(bytes + 42, udp_length - 8);
                low_latency::validate_pitch(payload);
                std::uint32_t sequence = 0;
                for (unsigned i = 0; i < 4; ++i) { sequence |= std::uint32_t{payload[4 + i]} << (8 * i); }
                if (sequence != expected_sequence) { ++sequence_errors; }
                expected_sequence = low_latency::advance_sequence(sequence, payload[2]);
                if (capture) { capture->packet(endpoint, real, after_real, metadata.status == 0 ? metadata.timestamp : 0,
                                              sequence, payload[2], static_cast<unsigned>(payload.size())); }
                if (xdp_timing) {
                    struct Timing { std::uint64_t mono; std::uint32_t queue, cpu; } timing{};
                    static_assert(sizeof(Timing) == 16);
                    std::memcpy(&timing, bytes - sizeof(timing), sizeof(timing));
                    if (timing.queue != queue || !timing.mono || timing.mono > endpoint) { throw std::runtime_error("Invalid XDP timing metadata"); }
                    xdp_stamps.push_back({metadata.timestamp, timing.mono, endpoint, sequence, timing.queue, timing.cpu});
                }
                if (!packets) { cpu_usage.start(); }
                messages += payload[2]; ++packets;
                trailer_bytes += descriptor.len - (ip_length + 14);
                recycle[n] = address & ~(std::uint64_t{chunk} - 1);
            }
            xsk_ring_cons__release(&rx, count);
            if (xsk_ring_prod__reserve(&fill, count, &fill_index) != count) { throw std::runtime_error("Recycle fill ring"); }
            for (std::uint32_t n = 0; n < count; ++n) { *xsk_ring_prod__fill_addr(&fill, fill_index + n) = recycle[n]; }
            xsk_ring_prod__submit(&fill, count);
        }
    } catch (const std::exception& e) { error = e.what(); }
    cpu_usage.finish();
    xdp_statistics stats{}; size = sizeof(stats);
    if (getsockopt(fd, SOL_XDP, XDP_STATISTICS, &stats, &size)) { throw std::runtime_error("XDP statistics"); }
    bool valid = error.empty() && packets == expected_packets && sequence_errors == 0 &&
                       stats.rx_dropped == 0 && stats.rx_invalid_descs == 0;
    if (capture) { valid = capture->finish(valid, error, "AF_XDP descriptor producer acquire to CLOCK_MONOTONIC") && valid; }
    if (xdp_timing) {
        std::ofstream output(std::string(argv[8]) + "-xdp.csv");
        output << "hardware_phc_ns,xdp_monotonic_ns,user_monotonic_ns,sequence,queue,cpu\n";
        for (const auto& stamp : xdp_stamps) {
            output << stamp.hardware << ',' << stamp.xdp << ',' << stamp.user << ',' << stamp.sequence << ',' << stamp.queue << ',' << stamp.cpu << '\n';
        }
        output.close(); if (!output) { throw std::runtime_error("XDP timing write failed"); }
    }
    rx_wait_for_release(release_file, [] { return stopped != 0; });
    s.detach();
    std::cout << "{\"receive_valid\":" << (valid ? "true" : "false") << ",\"zerocopy\":true,\"packets\":" << packets
              << ",\"pitch_messages\":" << messages << ",\"sequence_errors\":" << sequence_errors
              << ",\"rx_dropped\":" << stats.rx_dropped << ",\"rx_invalid_descs\":" << stats.rx_invalid_descs
              << ",\"trailer_bytes\":" << trailer_bytes << ",\"hardware_timestamps\":" << hardware_timestamps
              << ",\"timestamp_eopnotsupp\":" << timestamp_unsupported << ",\"timestamp_other_errors\":" << timestamp_other_errors
              << ",\"timestamp_enodata\":" << timestamp_enodata
              << ",\"wakeup\":\"" << wakeup << "\",\"frames\":" << entries << ",\"batch_limit\":" << batch_size
              << ",\"empty_peeks\":" << empty_peeks << ",\"poll_calls\":" << poll_calls << ",\"required_wakeups\":" << required_wakeups
              << ",\"max_rx_pending\":" << max_rx_pending << ",\"min_fill_available\":" << min_fill_available
              << ",\"rx_ring_full\":" << stats.rx_ring_full << ",\"rx_fill_ring_empty_descs\":" << stats.rx_fill_ring_empty_descs
              << ",\"tx_invalid_descs\":" << stats.tx_invalid_descs << ",\"tx_ring_empty_descs\":" << stats.tx_ring_empty_descs
;
    cpu_usage.write_json(std::cout);
    std::cout << ",\"hardware_latency_measured\":" << (capture && valid ? "true" : "false") << "}\n";
    if (!error.empty()) { std::cerr << error << '\n'; }
    return valid ? 0 : 1;
}
}
int main(int argc, char** argv) {
    try { return run(argc, argv); }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
