#pragma once

#include "rx_clock_capture.hpp"
#include <sys/resource.h>
#include <iostream>

// Identical CPU accounting across the receive APIs. Start on the first valid
// packet so link setup and the READY-to-sender wait do not affect utilization.
class RxCpuUsage {
    rusage process_before_{}, process_after_{}, rx_before_{}, rx_after_{};
    std::uint64_t start_ = 0, end_ = 0;
    static std::uint64_t micros(timeval value) {
        return static_cast<std::uint64_t>(value.tv_sec) * 1'000'000 +
               static_cast<std::uint64_t>(value.tv_usec);
    }
public:
    void start() {
        if (start_) { return; }
        if (getrusage(RUSAGE_SELF, &process_before_) || getrusage(RUSAGE_THREAD, &rx_before_)) {
            throw std::system_error(errno, std::generic_category(), "CPU accounting start");
        }
        start_ = rx_clock_now();
    }
    void finish() {
        if (!start_) { return; }
        end_ = rx_clock_now();
        if (getrusage(RUSAGE_SELF, &process_after_) || getrusage(RUSAGE_THREAD, &rx_after_)) {
            throw std::system_error(errno, std::generic_category(), "CPU accounting finish");
        }
    }
    void write_json(std::ostream& output) const {
        output << ",\"measurement_wall_ns\":" << end_ - start_
               << ",\"cpu_interval_start_monotonic_ns\":" << start_
               << ",\"cpu_interval_end_monotonic_ns\":" << end_
               << ",\"process_user_us\":" << micros(process_after_.ru_utime) - micros(process_before_.ru_utime)
               << ",\"process_system_us\":" << micros(process_after_.ru_stime) - micros(process_before_.ru_stime)
               << ",\"rx_user_us\":" << micros(rx_after_.ru_utime) - micros(rx_before_.ru_utime)
               << ",\"rx_system_us\":" << micros(rx_after_.ru_stime) - micros(rx_before_.ru_stime)
               << ",\"rx_voluntary_switches\":" << rx_after_.ru_nvcsw - rx_before_.ru_nvcsw
               << ",\"rx_involuntary_switches\":" << rx_after_.ru_nivcsw - rx_before_.ru_nivcsw;
    }
};

template<class Interrupted>
void rx_wait_for_release(const std::string& path, Interrupted interrupted) {
    if (path.empty()) { return; }
    std::cout << "CAPTURE_COMPLETE" << std::endl;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(30);
    while (!std::filesystem::exists(path) && !interrupted()) {
        if (std::chrono::steady_clock::now() >= deadline) {
            throw std::runtime_error("Timed out waiting for post-capture inventory");
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
}
