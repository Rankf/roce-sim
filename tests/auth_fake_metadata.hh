#ifndef __TESTS_AUTH_FAKE_METADATA_HH__
#define __TESTS_AUTH_FAKE_METADATA_HH__

#include <cstdint>
#include <functional>
#include <map>
#include <stdexcept>
#include <vector>

#include "../model/csrna/src/dev/rdma/auth_metadata.hh"

class FakeMetadataPort : public Auth::MetadataPort {
  public:
    Tick current = 0;
    Tick latency = 10;
    std::size_t inflightLimit = 32;
    std::size_t inflight = 0;
    uint64_t acceptedReads = 0;
    uint64_t readAttempts = 0;
    std::map<uint64_t, std::vector<uint8_t>> memory;
    std::multimap<Tick, std::function<void()>> events;

    Tick now() const override { return current; }

    void initialize(uint64_t address, const std::vector<uint8_t> &image) override {
        memory[address] = image;
    }

    bool read(uint64_t address,
            std::function<void(const std::vector<uint8_t> &)> response) override {
        ++readAttempts;
        if (inflight >= inflightLimit) {
            return false;
        }
        ++inflight;
        ++acceptedReads;
        events.emplace(current + latency, [this, address, response] {
            --inflight;
            response(memory[address]);
        });
        return true;
    }

    void schedule(std::function<void()> callback, Tick delay) override {
        events.emplace(current + delay, callback);
    }

    void runNext() {
        if (events.empty()) {
            throw std::runtime_error("no event available");
        }
        auto event = events.begin();
        current = event->first;
        auto callback = event->second;
        events.erase(event);
        callback();
    }

    void runUntil(Tick deadline) {
        while (!events.empty() && events.begin()->first <= deadline) {
            runNext();
        }
        if (current < deadline) {
            current = deadline;
        }
    }

    void runAll() {
        unsigned count = 0;
        while (!events.empty()) {
            if (++count > 1000000) {
                throw std::runtime_error("metadata event loop did not converge");
            }
            runNext();
        }
    }
};

#endif
