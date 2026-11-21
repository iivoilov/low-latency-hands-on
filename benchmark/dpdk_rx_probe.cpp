// Native ixgbe PMD RX probe with optional hardware timestamp/clock capture.
#include "low_latency/pitch.hpp"
#include "rx_benchmark.hpp"
#include <rte_eal.h>
#include <rte_ethdev.h>
#include <rte_mbuf.h>
#include <rte_mempool.h>
#include <rte_mbuf_dyn.h>
#include <rte_lcore.h>
#include <arpa/inet.h>
#include <array>
#include <chrono>
#include <csignal>
#include <cstring>
#include <iostream>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <thread>

namespace {
volatile std::sig_atomic_t stopped = 0;
void stop(int) { stopped = 1; }
void check(int result, const char* stage) {
    if (result < 0) { throw std::runtime_error(std::string(stage) + ": " + std::to_string(result)); }
}
struct Session {
    bool initialized = false, started = false;
    std::uint16_t port = 0;
    ~Session() {
        if (started) { rte_eth_dev_stop(port); rte_eth_dev_close(port); }
        if (initialized) { rte_eal_cleanup(); }
    }
};
struct Burst {
    std::array<rte_mbuf*, 32> packets{};
    std::uint16_t count = 0;
    ~Burst() {
        for (std::uint16_t i = 0; i < count; ++i) { rte_pktmbuf_free(packets[i]); }
    }
};
std::uint16_t checksum(std::span<const std::uint8_t> bytes) {
    std::uint32_t sum = 0;
    for (std::size_t i = 0; i < bytes.size(); i += 2) { sum += (unsigned{bytes[i]} << 8) | bytes[i + 1]; }
    while (sum >> 16) { sum = (sum & 65535) + (sum >> 16); }
    return static_cast<std::uint16_t>(~sum);
}
void join_group(std::uint16_t port, rte_mempool* pool, const std::array<std::uint8_t, 4>& source) {
    // IGMPv2 report for the lab group, so switch snooping learns this physical port.
    std::array<std::uint8_t, 60> frame{};
    const std::array<std::uint8_t, 6> destination{1, 0, 0x5e, 0x7f, 0, 1};
    std::memcpy(frame.data(), destination.data(), destination.size());
    rte_ether_addr mac{}; check(rte_eth_macaddr_get(port, &mac), "MAC address");
    std::memcpy(frame.data() + 6, mac.addr_bytes, 6);
    frame[12] = 8; frame[14] = 0x46; frame[16] = 0; frame[17] = 32;
    frame[22] = 1; frame[23] = 2;
    const std::array<std::uint8_t, 4> group{239, 255, 0, 1};
    std::memcpy(frame.data() + 26, source.data(), 4); std::memcpy(frame.data() + 30, group.data(), 4);
    frame[34] = 0x94; frame[35] = 4; // IPv4 Router Alert option.
    frame[38] = 0x16; std::memcpy(frame.data() + 42, group.data(), 4);
    auto value = checksum(std::span(frame).subspan(14, 24));
    frame[24] = static_cast<std::uint8_t>(value >> 8); frame[25] = static_cast<std::uint8_t>(value);
    value = checksum(std::span(frame).subspan(38, 8));
    frame[40] = static_cast<std::uint8_t>(value >> 8); frame[41] = static_cast<std::uint8_t>(value);
    auto* packet = rte_pktmbuf_alloc(pool);
    if (!packet) { throw std::runtime_error("IGMP mbuf allocation"); }
    auto* buffer = rte_pktmbuf_append(packet, static_cast<std::uint16_t>(frame.size()));
    if (!buffer) { rte_pktmbuf_free(packet); throw std::runtime_error("IGMP mbuf space"); }
    std::memcpy(buffer, frame.data(), frame.size());
    if (rte_eth_tx_burst(port, 0, &packet, 1) != 1) { rte_pktmbuf_free(packet); throw std::runtime_error("IGMP send"); }
}
int run(int argc, char** argv) {
    std::signal(SIGINT, stop); std::signal(SIGTERM, stop);
    int app = 0;
    for (int i = 1; i < argc; ++i) { if (std::string(argv[i]) == "--") { app = i + 1; break; } }
    if (!app || argc - app < 2) { throw std::runtime_error("dpdk_rx_probe EAL_OPTIONS -- PACKETS IPv4 [OUTPUT_PREFIX CALIBRATION_CPU] [--batch N] [--release-file PATH]"); }
    std::string prefix, release_file;
    unsigned long calibration_cpu = 0, batch_limit = 32;
    int option = app + 2;
    if (option < argc && std::string(argv[option]).rfind("--", 0) != 0) {
        if (option + 1 == argc) { throw std::runtime_error("Missing calibration CPU"); }
        prefix = argv[option++]; calibration_cpu = std::stoul(argv[option++]);
        batch_limit = 1;
    }
    for (; option < argc; ++option) {
        const std::string key = argv[option];
        if (++option == argc) { throw std::runtime_error("Missing option value"); }
        if (key == "--batch") { batch_limit = std::stoul(argv[option]); }
        else if (key == "--release-file") { release_file = argv[option]; }
        else { throw std::runtime_error("Unknown option: " + key); }
    }
    if (!batch_limit || batch_limit > 32 || calibration_cpu >= CPU_SETSIZE) { throw std::runtime_error("Invalid batch/CPU"); }
    if (batch_limit < 32 && prefix.empty()) { throw std::runtime_error("Small bursts require the scalar timestamp mode"); }
    if (!release_file.empty() && std::filesystem::exists(release_file)) { throw std::runtime_error("Release file already exists"); }
    std::array<std::uint8_t, 4> source{};
    if (inet_pton(AF_INET, argv[app + 1], source.data()) != 1) { throw std::runtime_error("Invalid IPv4"); }
    const auto expected_packets = std::stoull(argv[app]);
    if (!expected_packets || expected_packets > 20'000'000) { throw std::runtime_error("Invalid packet limit"); }
    Session s;
    check(rte_eal_init(argc, argv), "EAL init"); s.initialized = true;
    if (rte_eth_dev_count_avail() != 1) { throw std::runtime_error("Need exactly one allowlisted physical NIC"); }
    for (std::uint16_t port = 0; port < RTE_MAX_ETHPORTS; ++port) {
        if (rte_eth_dev_is_valid_port(port)) { s.port = port; break; }
    }
    rte_eth_dev_info info{}; check(rte_eth_dev_info_get(s.port, &info), "Device info");
    if (std::string(info.driver_name) != "net_ixgbe") { throw std::runtime_error("Expected native ixgbe PMD"); }
    const bool timestamp = (info.rx_offload_capa & RTE_ETH_RX_OFFLOAD_TIMESTAMP) != 0;
    rte_eth_conf configuration{};
    int timestamp_offset = -1;
    std::uint64_t timestamp_flag = 0;
    if (!prefix.empty()) {
        if (!timestamp) { throw std::runtime_error("Driver does not support RX timestamp offload"); }
        configuration.rxmode.offloads |= RTE_ETH_RX_OFFLOAD_TIMESTAMP;
        check(rte_mbuf_dyn_rx_timestamp_register(&timestamp_offset, &timestamp_flag), "Timestamp dynamic field");
    }
    check(rte_eth_dev_configure(s.port, 1, 1, &configuration), "Configure one RX/TX queue");
    auto* pool = rte_pktmbuf_pool_create("rx_probe_pool", 8191, 256, 0, RTE_MBUF_DEFAULT_BUF_SIZE, rte_socket_id());
    if (!pool) { throw std::runtime_error("Mbuf pool allocation"); }
    check(rte_eth_rx_queue_setup(s.port, 0, 512, rte_socket_id(), &info.default_rxconf, pool), "RX queue");
    check(rte_eth_tx_queue_setup(s.port, 0, 512, rte_socket_id(), &info.default_txconf), "TX queue");
    check(rte_eth_dev_start(s.port), "Start port"); s.started = true;
    check(rte_eth_allmulticast_enable(s.port), "Multicast filter");
    bool linked = false;
    for (unsigned i = 0; i < 100; ++i) {
        rte_eth_link link{}; check(rte_eth_link_get_nowait(s.port, &link), "Link query");
        if (link.link_status) { linked = true; break; }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    if (!linked) { throw std::runtime_error("No link"); }
    std::unique_ptr<RxClockCapture> capture;
    if (!prefix.empty()) {
        capture = std::make_unique<RxClockCapture>(prefix, "X550 raw RX clock ticks (nominal ns)", expected_packets,
                    static_cast<unsigned>(rte_lcore_id()), static_cast<unsigned>(calibration_cpu), [&] {
                        std::uint64_t value = 0; check(rte_eth_read_clock(s.port, &value), "Device clock read"); return value;
                    });
    }
    join_group(s.port, pool, source);
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    RxCpuUsage cpu_usage;
    std::uint64_t packets = 0, messages = 0, sequence_errors = 0, timestamp_flags = 0, hardware_timestamps = 0;
    std::uint32_t expected_sequence = 1;
    std::string error;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(70);
    std::cout << "READY port=30001 driver=" << info.driver_name << " timestamp_offload=" << timestamp << std::endl;
    try {
        while (!stopped && packets < expected_packets && std::chrono::steady_clock::now() < deadline) {
            Burst batch;
            // ixgbe's vector RX path needs a burst large enough for its vector group.
            batch.count = rte_eth_rx_burst(s.port, 0, batch.packets.data(), static_cast<std::uint16_t>(batch_limit));
            const auto endpoint = capture && batch.count ? rx_clock_now() : 0;
            const auto real = capture && batch.count ? rx_clock_now(CLOCK_REALTIME) : 0;
            const auto after_real = capture && batch.count ? rx_clock_now() : 0;
            for (std::uint16_t i = 0; i < batch.count; ++i) {
                const auto* packet = batch.packets[i];
                if (packet->nb_segs != 1) { throw std::runtime_error("Unexpected segmented frame"); }
                const auto* bytes = rte_pktmbuf_mtod(packet, const std::uint8_t*);
                const auto length = packet->data_len;
                if (length < 42 || bytes[12] != 8 || bytes[13] != 0 || bytes[14] != 0x45 || bytes[23] != 17 ||
                    bytes[30] != 239 || bytes[31] != 255 || bytes[32] != 0 || bytes[33] != 1 ||
                    bytes[36] != (30001 >> 8) || bytes[37] != (30001 & 255)) { continue; }
                const auto udp_length = (unsigned{bytes[38]} << 8) | bytes[39];
                if (udp_length < 16 || udp_length + 34 > length) { throw std::runtime_error("Invalid UDP length"); }
                const std::span<const std::uint8_t> payload(bytes + 42, udp_length - 8);
                low_latency::validate_pitch(payload);
                std::uint32_t sequence = 0;
                for (unsigned i = 0; i < 4; ++i) { sequence |= std::uint32_t{payload[4 + i]} << (8 * i); }
                if (sequence != expected_sequence) { ++sequence_errors; }
                expected_sequence = low_latency::advance_sequence(sequence, payload[2]);
                if (capture) {
                    const bool available = (packet->ol_flags & timestamp_flag) != 0;
                    const auto hardware = available ? *RTE_MBUF_DYNFIELD(packet, timestamp_offset, const rte_mbuf_timestamp_t *) : 0;
                    hardware_timestamps += available && hardware != 0;
                    capture->packet(endpoint, real, after_real, hardware, sequence, payload[2], static_cast<unsigned>(payload.size()));
                }
                if (!packets) { cpu_usage.start(); }
                ++packets; messages += payload[2]; timestamp_flags += (packet->ol_flags & RTE_MBUF_F_RX_IEEE1588_TMST) != 0;
            }
        }
    } catch (const std::exception& e) { error = e.what(); }
    cpu_usage.finish();
    rte_eth_stats stats{}; check(rte_eth_stats_get(s.port, &stats), "Statistics");
    bool valid = error.empty() && packets == expected_packets && sequence_errors == 0 && stats.imissed == 0 && stats.rx_nombuf == 0;
    if (capture) { valid = capture->finish(valid, error, "rte_eth_rx_burst return to CLOCK_MONOTONIC (shared batch endpoint)") && valid; }
    rx_wait_for_release(release_file, [] { return stopped != 0; });
    std::cout << "{\"receive_valid\":" << (valid ? "true" : "false") << ",\"packets\":" << packets
              << ",\"pitch_messages\":" << messages << ",\"sequence_errors\":" << sequence_errors
              << ",\"imissed\":" << stats.imissed << ",\"ierrors\":" << stats.ierrors << ",\"rx_nombuf\":" << stats.rx_nombuf
              << ",\"timestamp_offload_advertised\":" << (timestamp ? "true" : "false") << ",\"ptp_timestamp_flags\":" << timestamp_flags
              << ",\"rx_burst_size\":" << batch_limit << ",\"hardware_timestamps\":" << hardware_timestamps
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
