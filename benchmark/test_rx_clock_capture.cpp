#include "rx_benchmark.hpp"
#include <unistd.h>
#include <iostream>
#include <iterator>
#include <sstream>

namespace {
void check(bool condition, const char* message) { if (!condition) { throw std::runtime_error(message); } }
template<class F> void rejects(F f) {
    bool rejected = false;
    try { f(); } catch (const std::exception&) { rejected = true; }
    check(rejected, "Expected rejection");
}
unsigned allowed_cpu() {
    cpu_set_t mask; CPU_ZERO(&mask);
    check(sched_getaffinity(0, sizeof(mask), &mask) == 0, "Read allowed CPUs");
    for (unsigned cpu = 0; cpu < CPU_SETSIZE; ++cpu) { if (CPU_ISSET(cpu, &mask)) { return cpu; } }
    throw std::runtime_error("No allowed CPU");
}
struct Directory {
    std::string name;
    Directory() {
        char pattern[] = "/tmp/rx-clock-test-XXXXXX";
        const auto* path = mkdtemp(pattern); check(path != nullptr, "Temporary directory"); name = path;
    }
    ~Directory() { std::filesystem::remove_all(name); }
};
std::string read(const std::string& path) {
    std::ifstream stream(path);
    return {std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
}
std::uint64_t record(RxClockCapture& capture, std::uint64_t hardware) {
    const auto mono = rx_clock_now(), real = rx_clock_now(CLOCK_REALTIME), after = rx_clock_now();
    capture.packet(mono, real, after, hardware, 1, 1, 32);
    return hardware;
}
}
int main() {
    try {
        Directory directory;
        const auto cpu = allowed_cpu();
        {
            RxCpuUsage unused;
            unused.finish();
            std::ostringstream empty;
            unused.write_json(empty);
            check(empty.str().find("\"measurement_wall_ns\":0") != std::string::npos,
                  "CPU accounting must exclude waiting before the first packet");
            RxCpuUsage usage;
            usage.start();
            usage.start(); // The first packet establishes the start once.
            usage.finish();
            std::ostringstream report;
            usage.write_json(report);
            check(report.str().find("\"cpu_interval_start_monotonic_ns\":0") == std::string::npos,
                  "Active CPU interval has no start");
            check(report.str().find("\"rx_user_us\":") != std::string::npos,
                  "CPU report lacks RX accounting");
        }
        auto clock = [] { return rx_clock_now() + 1'000'000; };
        const auto complete = directory.name + "/complete";
        std::uint64_t packet_hardware = 0;
        {
            RxClockCapture capture(complete, "fabricated clock", 1, cpu, cpu, clock);
            packet_hardware = record(capture, clock());
            rejects([&] { record(capture, clock()); });
            check(capture.finish(true, "", "fabricated endpoint"), "Complete capture rejected");
        }
        const auto metadata = read(complete + "-capture.json");
        check(metadata.find("\"capture_valid\":true") != std::string::npos, "Complete report invalid");
        std::ifstream anchors(complete + "-clocks.csv");
        std::size_t lines = 0; std::string line;
        std::uint64_t last_hardware = 0;
        while (std::getline(anchors, line)) {
            if (lines != 0) { last_hardware = std::stoull(line.substr(0, line.find(','))); }
            ++lines;
        }
        check(lines >= 3, "Short capture must have anchors before and after packets");
        check(last_hardware >= packet_hardware, "Last packet is outside final clock anchor");
        rejects([&] { RxClockCapture duplicate(complete, "test", 1, cpu, cpu, clock); });
        check(read(complete + "-capture.json") == metadata, "Existing output was overwritten");
        {
            RxClockCapture capture(directory.name + "/missing", "test", 2, cpu, cpu, clock);
            record(capture, clock()); record(capture, 0);
            check(!capture.finish(true, "", "test"), "Missing timestamp accepted");
        }
        {
            RxClockCapture capture(directory.name + "/loss", "test", 1, cpu, cpu, clock);
            record(capture, clock());
            check(!capture.finish(false, "receive loss", "test"), "Failed receive accepted");
        }
        rejects([&] {
            RxClockCapture capture(directory.name + "/clock-error", "test", 1, cpu, cpu,
                []() -> std::uint64_t { throw std::runtime_error("fabricated clock read failure"); });
        });
        {
            // Stop while the last candidate of a later clock sample is in
            // progress. Its earlier, narrower candidate precedes the packet.
            // A final sample must follow observation of the stop request.
            std::promise<void> reading, release;
            auto entered = reading.get_future();
            auto unblock = release.get_future().share();
            unsigned calls = 0;
            const auto prefix = directory.name + "/stop-during-sample";
            RxClockCapture capture(prefix, "test", 1, cpu, cpu, [&] {
                const auto value = clock();
                if (++calls == 50) { reading.set_value(); unblock.wait(); }
                return value;
            });
            if (entered.wait_for(std::chrono::seconds(2)) != std::future_status::ready) {
                release.set_value();
                throw std::runtime_error("Calibration did not enter delayed clock read");
            }
            const auto hardware = record(capture, clock());
            std::jthread releaser([&] {
                std::this_thread::sleep_for(std::chrono::milliseconds(20));
                release.set_value();
            });
            check(capture.finish(true, "", "test"), "Stop-during-sample capture rejected");
            std::ifstream clocks(prefix + "-clocks.csv");
            std::getline(clocks, line); // Header.
            std::uint64_t final_hardware = 0;
            while (std::getline(clocks, line)) { final_hardware = std::stoull(line.substr(0, line.find(','))); }
            check(final_hardware >= hardware, "Stop during sampling left final packet unbracketed");
        }
        std::cout << "RX clock capture checks passed\n";
    } catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
}
