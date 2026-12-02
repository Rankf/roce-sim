#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <memory>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

#include "../model/csrna/src/dev/rdma/auth_engine.hh"
#include "auth_fake_metadata.hh"

using namespace Auth;

namespace {

void require(bool condition, const std::string &message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

void buildStore(Store &store) {
    for (unsigned tenant = 0; tenant < 8; ++tenant) {
        for (unsigned local = 0; local < 32; ++local) {
            uint32_t objectIndex = tenant * 32 + local;
            uint32_t objectId = objectIndex + 1;
            uint64_t base = 0x100000 + uint64_t(objectIndex) * 0x10000;
            ObjectRecord object;
            object.instance = {objectId, 1};
            object.native = {objectId, 1, base, 0x10000, 1};
            require(store.registerObject(object), "object registration");
            PermissionDescriptor descriptor;
            descriptor.descriptorId = objectId;
            descriptor.intervals.emplace_back(0, 0x10000, PermissionRead);
            require(store.registerDescriptor(descriptor), "descriptor registration");
            GrantRecord root;
            root.grantId = objectId;
            root.incarnation = 1;
            root.holder = {tenant, 0, 1};
            root.object = object.instance;
            root.descriptorId = descriptor.descriptorId;
            root.delegable = true;
            require(store.createGrant(root), "root grant");
            GrantRecord parent = root;
            parent.grantId = 256 + objectId;
            parent.holder = {tenant, 1, 1};
            parent.parentId = root.grantId;
            parent.parentIncarnation = 1;
            require(store.createGrant(parent), "parent grant");
            for (unsigned child = 0; child < 10; ++child) {
                SubjectInstance subject = {tenant, child + 2, 1};
                SessionKey session(tenant * 10 + child + 1, 1, 1);
                require(store.bindSubject(session, subject), "subject binding");
                GrantRecord leaf = parent;
                leaf.grantId = 513 + objectIndex * 10 + child;
                leaf.holder = subject;
                leaf.parentId = parent.grantId;
                leaf.parentIncarnation = 1;
                leaf.delegable = false;
                std::string error;
                require(store.createGrant(leaf, &error), error);
            }
        }
    }
}

struct Request {
    ObjectInstance object;
    SessionKey session;
    uint64_t base;
    uint64_t planned;
};

Request makeRequest(unsigned width, bool hot, uint64_t index,
        std::mt19937 &random) {
    unsigned objectIndex;
    unsigned child;
    if (hot && random() % 100 < 90) {
        unsigned hotIndex = random() % 80;
        objectIndex = hotIndex;
        child = hotIndex % 10;
    } else {
        objectIndex = random() % 256;
        unsigned degree = width / 256;
        child = random() % degree;
    }
    unsigned tenant = objectIndex / 32;
    Request request;
    request.object = {objectIndex + 1, 1};
    request.session = {tenant * 10 + child + 1, 1, 1};
    request.base = 0x100000 + uint64_t(objectIndex) * 0x10000;
    request.planned = index;
    return request;
}

NativeGuard guardFor(const Request &request) {
    return NativeGuard(request.object.objectId, 1, request.base, 0x10000, 1, true);
}

uint64_t calibrate(bool hot, unsigned count) {
    Store store;
    buildStore(store);
    FakeMetadataPort port;
    Engine engine(&store, &port);
    std::mt19937 random(11);
    Tick start = port.now();
    for (unsigned index = 0; index < count; ++index) {
        Request request = makeRequest(256, hot, index, random);
        auto operation = store.beginOperation(request.session, LogicalOp::Read,
                request.base + 4096, 256);
        require(engine.trySubmit(operation, guardFor(request),
                    [&](const Decision &decision) {
                        require(decision.allow, "calibration request denied");
                        store.completeOperation(operation);
                    }) == SubmitResult::Accepted, "calibration backpressure");
        port.runAll();
    }
    Tick elapsed = port.now() - start;
    return std::max<uint64_t>(1, 2 * elapsed / count);
}

struct Result {
    std::string pattern;
    unsigned width;
    unsigned seed;
    uint64_t interval;
    uint64_t allowed = 0;
    uint64_t denied = 0;
    uint64_t backpressure = 0;
    uint64_t metadataReads = 0;
    uint64_t hits = 0;
    uint64_t misses = 0;
    uint64_t p50 = 0;
    uint64_t p99 = 0;
    uint64_t elapsed = 0;
};

Result runCase(unsigned width, bool hot, unsigned seed, uint64_t interval,
        unsigned warmup, unsigned measured) {
    Store store;
    buildStore(store);
    FakeMetadataPort port;
    Engine engine(&store, &port);
    std::mt19937 random(seed);
    std::vector<uint64_t> latencies;
    latencies.reserve(measured);
    uint64_t denied = 0;
    uint64_t total = warmup + measured;
    for (uint64_t index = 0; index < total; ++index) {
        Request request = makeRequest(width, hot, index * interval, random);
        request.planned = index * interval;
        port.runUntil(request.planned);
        auto operation = store.beginOperation(request.session, LogicalOp::Read,
                request.base + 4096, 256);
        uint64_t planned = request.planned;
        SubmitResult result;
        while (true) {
            result = engine.trySubmit(operation, guardFor(request),
                    [&, index, operation, planned](const Decision &decision) {
                        if (!decision.allow) {
                            throw std::runtime_error("valid capacity request denied");
                        }
                        if (index >= warmup) {
                            require(port.now() >= planned,
                                    "completion precedes planned submission");
                            latencies.push_back(port.now() - planned);
                        }
                        store.completeOperation(operation);
                    });
            if (result != SubmitResult::Backpressure) {
                break;
            }
            port.runUntil(port.now() + 1);
        }
        if (result == SubmitResult::Denied) {
            ++denied;
        }
    }
    port.runAll();
    std::sort(latencies.begin(), latencies.end());
    Result result;
    result.pattern = hot ? "hot" : "uniform";
    result.width = width;
    result.seed = seed;
    result.interval = interval;
    result.allowed = latencies.size();
    result.denied = denied;
    result.backpressure = engine.backpressureCount();
    result.metadataReads = engine.metadataReads();
    result.hits = engine.cacheHits();
    result.misses = engine.cacheMisses();
    result.elapsed = port.now();
    if (!latencies.empty()) {
        result.p50 = latencies[latencies.size() / 2];
        result.p99 = latencies[std::min(latencies.size() - 1,
                latencies.size() * 99 / 100)];
    }
    require(result.allowed == measured,
            "measured request count mismatch: " + std::to_string(result.allowed));
    require(denied == 0, "valid trace produced denied operations");
    require(engine.pendingCount() == 0 && engine.missCount() == 0,
            "capacity run did not drain");
    require(engine.activeOperationCount() == 0,
            "capacity run retained active operations");
    return result;
}

} // namespace

int main(int argc, char **argv) {
    try {
        bool quick = argc > 1 && std::string(argv[1]) == "--quick";
        unsigned warmup = quick ? 256 : 16384;
        unsigned measured = quick ? 2048 : 131072;
        unsigned calibration = quick ? 256 : 16384;
        uint64_t uniformInterval = calibrate(false, calibration);
        uint64_t hotInterval = calibrate(true, calibration);
        std::string directory = "results/auth/capacity-v01";
        std::string command = "mkdir -p " + directory;
        if (std::system(command.c_str()) != 0) {
            throw std::runtime_error("cannot create capacity result directory");
        }
        std::ofstream output(directory + "/summary.csv");
        output << "case,pattern,width,seed,interval,allowed,denied,backpressure,"
            "metadata_reads,cache_hits,cache_misses,p50,p99,elapsed_ticks\n";
        const unsigned widths[] = {256, 512, 1024, 2048};
        const unsigned seeds[] = {11, 23, 47};
        for (unsigned width : widths) {
            for (unsigned seed : seeds) {
                Result uniform = runCase(width, false, seed, uniformInterval,
                        warmup, measured);
                Result hot = runCase(width, true, seed, hotInterval,
                        warmup, measured);
                for (const Result *result : {&uniform, &hot}) {
                    std::string prefix = (result->pattern == "hot" ? "H" : "U");
                    std::string suffix = "0" + std::to_string(width / 256);
                    output << prefix + suffix << ',' << result->pattern << ','
                        << result->width << ',' << result->seed << ','
                        << result->interval << ',' << result->allowed << ','
                        << result->denied << ',' << result->backpressure << ','
                        << result->metadataReads << ',' << result->hits << ','
                        << result->misses << ',' << result->p50 << ','
                        << result->p99 << ',' << result->elapsed << '\n';
                }
            }
        }
        output.close();
        std::cout << "AUTH_CAPACITY=PASS cases=24 warmup=" << warmup
            << " measured=" << measured << " output=" << directory
            << "/summary.csv\n";
        return 0;
    } catch (const std::exception &error) {
        std::cerr << "AUTH_CAPACITY=FAIL reason=\"" << error.what() << "\"\n";
        return 1;
    }
}
