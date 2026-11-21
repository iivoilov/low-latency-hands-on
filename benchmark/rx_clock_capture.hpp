#pragma once

// Receiver-local device-clock correlation shared by the two optional RX probes.
#include <pthread.h>
#include <time.h>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <future>
#include <iomanip>
#include <limits>
#include <stdexcept>
#include <string>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

inline std::uint64_t rx_clock_now(clockid_t clock = CLOCK_MONOTONIC) {
    timespec value{};
    if (clock_gettime(clock, &value)) { throw std::system_error(errno, std::generic_category(), "clock_gettime"); }
    return static_cast<std::uint64_t>(value.tv_sec) * 1'000'000'000 + static_cast<std::uint64_t>(value.tv_nsec);
}

class RxClockCapture {
    struct Anchor { std::uint64_t hardware, before, after; };
    struct Packet {
        std::uint64_t user, real, after_real, hardware;
        std::uint32_t sequence;
        unsigned messages, bytes;
    };
    std::string prefix_, domain_;
    std::size_t expected_;
    unsigned rx_cpu_, calibration_cpu_;
    std::function<std::uint64_t()> read_;
    std::vector<Anchor> anchors_;
    std::vector<Packet> packets_;
    std::atomic<bool> stop_{false};
    std::string calibration_error_;
    std::jthread calibrator_;

    Anchor sample() {
        Anchor best{};
        auto width = std::numeric_limits<std::uint64_t>::max();
        for (unsigned i = 0; i < 25; ++i) {
            Anchor a{};
            a.before = rx_clock_now(); a.hardware = read_(); a.after = rx_clock_now();
            if (a.after - a.before < width) { best = a; width = a.after - a.before; }
        }
        return best;
    }
    void join() {
        stop_.store(true, std::memory_order_release);
        if (calibrator_.joinable()) { calibrator_.join(); }
    }
public:
    RxClockCapture(std::string prefix, std::string domain, std::size_t expected,
                   unsigned rx_cpu, unsigned calibration_cpu, std::function<std::uint64_t()> read)
        : prefix_(std::move(prefix)), domain_(std::move(domain)), expected_(expected),
          rx_cpu_(rx_cpu), calibration_cpu_(calibration_cpu), read_(std::move(read)) {
        if (prefix_.empty() || calibration_cpu_ >= CPU_SETSIZE) { throw std::runtime_error("Invalid capture arguments"); }
        for (const auto* suffix : {"-packets.csv", "-clocks.csv", "-capture.json"}) {
            if (std::filesystem::exists(prefix_ + suffix)) { throw std::runtime_error("Capture output already exists"); }
        }
        packets_.reserve(expected_); anchors_.reserve(10000);
        std::promise<void> ready;
        auto initial = ready.get_future();
        calibrator_ = std::jthread([&, this] {
            bool announced = false;
            try {
                cpu_set_t cpus; CPU_ZERO(&cpus); CPU_SET(calibration_cpu_, &cpus);
                const int code = pthread_setaffinity_np(pthread_self(), sizeof(cpus), &cpus);
                if (code) { throw std::system_error(code, std::generic_category(), "calibration affinity"); }
                anchors_.push_back(sample());
                ready.set_value(); announced = true;
                for (;;) {
                    for (unsigned i = 0; i < 10 && !stop_.load(std::memory_order_relaxed); ++i) {
                        std::this_thread::sleep_for(std::chrono::milliseconds(10));
                    }
                    // Observe stop before sampling: a stop observed after a
                    // completed sample could leave the last packet unbracketed.
                    const bool finishing = stop_.load(std::memory_order_acquire);
                    anchors_.push_back(sample());
                    if (finishing) { break; }
                }
            } catch (const std::exception& failure) {
                if (!announced) { ready.set_exception(std::current_exception()); }
                else { calibration_error_ = failure.what(); }
            }
        });
        initial.get();
    }
    ~RxClockCapture() { join(); }
    void packet(std::uint64_t endpoint, std::uint64_t real, std::uint64_t after_real,
                std::uint64_t hardware, std::uint32_t sequence, unsigned messages, unsigned bytes) {
        if (packets_.size() == expected_) { throw std::runtime_error("Capture packet capacity exceeded"); }
        packets_.push_back({endpoint, real, after_real, hardware, sequence, messages, bytes});
    }
    bool finish(bool receive_valid, std::string error, const std::string& endpoint) {
        join();
        if (!calibration_error_.empty()) { error += calibration_error_; }
        std::size_t hardware = 0;
        std::ofstream packets(prefix_ + "-packets.csv");
        packets << "user_monotonic_ns,user_realtime_ns,monotonic_after_realtime_ns,hardware_phc_ns,software_realtime_ns,sequence,messages,payload_bytes\n";
        for (const auto& p : packets_) {
            hardware += p.hardware != 0;
            packets << p.user << ',' << p.real << ',' << p.after_real << ',' << p.hardware << ",0,"
                    << p.sequence << ',' << p.messages << ',' << p.bytes << '\n';
        }
        std::ofstream clocks(prefix_ + "-clocks.csv");
        clocks << "hardware_phc_ns,monotonic_before_ns,monotonic_after_ns\n";
        for (const auto& a : anchors_) { clocks << a.hardware << ',' << a.before << ',' << a.after << '\n'; }
        const bool valid = receive_valid && error.empty() && packets_.size() == expected_ && hardware == expected_;
        std::ofstream report(prefix_ + "-capture.json");
        report << std::boolalpha << "{\"capture_valid\":" << valid << ",\"mode\":\"hardware\",\"clock_domain\":" << std::quoted(domain_)
               << ",\"endpoint\":" << std::quoted(endpoint) << ",\"packets\":" << packets_.size() << ",\"expected_packets\":" << expected_
               << ",\"hardware_timestamps\":" << hardware << ",\"software_timestamps\":0,\"rx_cpu\":" << rx_cpu_
               << ",\"calibration_cpu\":" << calibration_cpu_ << ",\"calibration_anchors\":" << anchors_.size()
               << ",\"error\":" << std::quoted(error) << "}\n";
        packets.close(); clocks.close(); report.close();
        if (!packets || !clocks || !report) { throw std::runtime_error("Capture write failed"); }
        return valid;
    }
};
