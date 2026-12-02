#include <cstdint>
#include <functional>
#include <iostream>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "../model/csrna/src/dev/rdma/auth_engine.hh"

using namespace Auth;

namespace {

void require(bool condition, const std::string &message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

#include "auth_fake_metadata.hh"

NativeGuard guard() {
    return {9, 7, 0x10000, 0x10000, 1, true};
}

std::unique_ptr<Store> freshStore() {
    std::unique_ptr<Store> store(new Store());
    std::string error;
    require(store->loadConfig("configs/auth/semantic_v01.conf", &error), error);
    return store;
}

std::shared_ptr<Operation> begin(Store &store) {
    return store.beginOperation({1, 2, 1}, LogicalOp::Read, 0x11000, 256);
}

void installMany(Store &store, unsigned count) {
    SessionKey session = {1, 2, 1};
    require(store.bindSubject(session, {1, 10, 1}), "session");
    PermissionDescriptor descriptor;
    descriptor.descriptorId = 100;
    descriptor.intervals.emplace_back(0, 0x1000, PermissionRead);
    require(store.registerDescriptor(descriptor), "descriptor");
    for (unsigned index = 0; index < count; ++index) {
        uint32_t id = index + 1;
        ObjectRecord object;
        object.instance = {id, 1};
        object.native = {id, 1, 0x10000 + uint64_t(id) * 0x1000, 0x1000, 1};
        require(store.registerObject(object), "object");
        GrantRecord root;
        root.grantId = 1000 + id;
        root.incarnation = 1;
        root.holder = {1, 1, 1};
        root.object = object.instance;
        root.descriptorId = 100;
        root.delegable = true;
        require(store.createGrant(root), "root");
        GrantRecord leaf = root;
        leaf.grantId = 2000 + id;
        leaf.holder = {1, 10, 1};
        leaf.parentId = root.grantId;
        leaf.parentIncarnation = 1;
        leaf.delegable = false;
        require(store.createGrant(leaf), "leaf");
    }
}

void run(const std::string &name, const std::function<void()> &test) {
    test();
    std::cout << "PASS " << name << "\n";
}

} // namespace

int main() {
    try {
        run("F miss waits for metadata then hits", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            auto operation = begin(*store);
            bool allowed = false;
            require(engine.trySubmit(operation, guard(), [&](const Decision &decision) {
                        allowed = decision.allow;
                    }) == SubmitResult::Accepted, "miss not accepted");
            require(!allowed && port.acceptedReads == 1, "miss completed synchronously");
            require(engine.pendingCount() == 1 && engine.missCount() == 1,
                    "miss not registered");
            port.runAll();
            require(allowed, "metadata response did not admit");
            require(engine.cacheEntryCount() == 1, "metadata not cached");
            auto second = begin(*store);
            allowed = false;
            require(engine.trySubmit(second, guard(), [&](const Decision &decision) {
                        allowed = decision.allow;
                    }) == SubmitResult::Accepted, "hit not accepted");
            port.runAll();
            require(allowed && port.acceptedReads == 1, "hit issued metadata read");
            require(engine.directoryWait() > 0, "directory reads had no timing cost");
            store->completeOperation(operation);
            store->completeOperation(second);
        });

        run("F native rejection does not issue metadata", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            NativeGuard invalid = guard();
            invalid.nativeValid = false;
            require(engine.trySubmit(begin(*store), invalid,
                        [](const Decision &) {}) == SubmitResult::Denied,
                    "invalid native guard accepted");
            require(port.acceptedReads == 0, "native rejection issued metadata");
        });

        run("F miss slots apply bounded backpressure", [] {
            std::unique_ptr<Store> store(new Store());
            installMany(*store, 33);
            FakeMetadataPort port;
            port.inflightLimit = 1;
            Engine engine(store.get(), &port);
            unsigned accepted = 0;
            for (unsigned index = 0; index < 33; ++index) {
                uint64_t base = 0x10000 + uint64_t(index + 1) * 0x1000;
                auto operation = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                        base, 256);
                NativeGuard native(index + 1, 1, base, 0x1000, 1, true);
                if (engine.trySubmit(operation, native, [](const Decision &) {}) ==
                        SubmitResult::Accepted) {
                    ++accepted;
                }
            }
            require(accepted == 32, "miss queue did not stop at 32");
            require(engine.backpressureCount() == 1, "missing backpressure");
        });

        run("F pending admission capacity", [] {
            std::unique_ptr<Store> store(new Store());
            installMany(*store, 65);
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            for (unsigned index = 0; index < 65; ++index) {
                uint64_t base = 0x10000 + uint64_t(index + 1) * 0x1000;
                auto operation = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                        base, 256);
                NativeGuard native(index + 1, 1, base, 0x1000, 1, true);
                require(engine.trySubmit(operation, native, [](const Decision &) {}) ==
                        SubmitResult::Accepted, "cache warmup failed");
                port.runAll();
            }
            unsigned accepted = 0;
            for (unsigned index = 0; index < 65; ++index) {
                uint64_t base = 0x10000 + uint64_t(index + 1) * 0x1000;
                auto operation = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                        base, 256);
                NativeGuard native(index + 1, 1, base, 0x1000, 1, true);
                if (engine.trySubmit(operation, native, [](const Decision &) {}) ==
                        SubmitResult::Accepted) {
                    ++accepted;
                }
            }
            require(accepted == 64 && engine.pendingCount() == 64,
                    "pending admission capacity mismatch");
            require(engine.backpressureCount() == 1,
                    "pending admission did not apply backpressure");
        });

        run("F update fence capacity", [] {
            std::unique_ptr<Store> store(new Store());
            installMany(*store, 9);
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            for (uint64_t id = 2001; id <= 2008; ++id) {
                std::string error;
                require(engine.revokeGrant(id, 1, &error), error);
            }
            std::string error;
            require(!engine.revokeGrant(2009, 1, &error),
                    "ninth concurrent update fence accepted");
            require(engine.fenceCount() == 8, "update fence count mismatch");
        });

        run("F metadata retry converges", [] {
            std::unique_ptr<Store> store(new Store());
            installMany(*store, 2);
            FakeMetadataPort port;
            port.inflightLimit = 1;
            Engine engine(store.get(), &port);
            for (unsigned index = 0; index < 2; ++index) {
                uint64_t base = 0x10000 + uint64_t(index + 1) * 0x1000;
                auto operation = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                        base, 256);
                NativeGuard native(index + 1, 1, base, 0x1000, 1, true);
                require(engine.trySubmit(operation, native, [](const Decision &) {}) ==
                        SubmitResult::Accepted, "metadata submit failed");
            }
            port.runAll();
            require(port.readAttempts > port.acceptedReads &&
                    port.acceptedReads == 2, "miss retry was not issued");
            require(engine.missCount() == 0, "misses did not drain");
        });

        run("F revoke invalidates pending candidate", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            auto operation = begin(*store);
            bool allowed = true;
            require(engine.trySubmit(operation, guard(), [&](const Decision &decision) {
                        allowed = decision.allow;
                    }) == SubmitResult::Accepted, "submit failed");
            std::string error;
            require(engine.revokeGrant(2, 1, &error), error);
            port.runAll();
            require(!allowed, "revoked candidate admitted");
            require(engine.commitRevokes() == 1, "revoke not committed");
            require(engine.trySubmit(begin(*store), guard(),
                        [](const Decision &) {}) == SubmitResult::Denied,
                    "revoked grant accepted new operation");
        });

        run("F parent revoke blocks cache hit at final admission", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            auto first = begin(*store);
            require(engine.trySubmit(first, guard(), [](const Decision &) {}) ==
                    SubmitResult::Accepted, "initial miss failed");
            port.runAll();
            auto second = begin(*store);
            bool allowed = true;
            require(engine.trySubmit(second, guard(), [&](const Decision &decision) {
                        allowed = decision.allow;
                    }) == SubmitResult::Accepted, "cache hit failed");
            std::string error;
            require(engine.revokeGrant(1, 1, &error), error);
            port.runAll();
            require(!allowed, "parent revocation allowed stale cache hit");
            store->completeOperation(first);
        });

        run("F drain waits for admitted operation", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            auto operation = begin(*store);
            require(engine.trySubmit(operation, guard(), [](const Decision &) {}) ==
                    SubmitResult::Accepted, "submit failed");
            port.runAll();
            std::string error;
            require(engine.revokeGrant(2, 1, &error), error);
            port.runAll();
            require(!engine.drainComplete(2, 1, &error),
                    "drain completed before operation release");
            store->completeOperation(operation);
            require(engine.drainComplete(2, 1, &error), error);
        });

        run("F reset invalidates pending operation", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            auto operation = begin(*store);
            bool allowed = true;
            require(engine.trySubmit(operation, guard(), [&](const Decision &decision) {
                        allowed = decision.allow;
                    }) == SubmitResult::Accepted, "submit failed");
            engine.resetLocalQpn(1);
            port.runAll();
            require(!allowed, "reset operation admitted");
        });

        run("A05 cache replacement preserves admitted snapshot", [] {
            std::unique_ptr<Store> store(new Store());
            installMany(*store, 600);
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            std::shared_ptr<Operation> first;
            for (unsigned index = 0; index < 600; ++index) {
                uint64_t base = 0x10000 + uint64_t(index + 1) * 0x1000;
                auto operation = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                        base, 256);
                if (index == 0) {
                    first = operation;
                }
                NativeGuard native(index + 1, 1, base, 0x1000, 1, true);
                require(engine.trySubmit(operation, native, [](const Decision &) {}) ==
                        SubmitResult::Accepted, "cache warmup failed");
                port.runAll();
            }
            require(engine.cacheEntryCount() == 512, "cache capacity mismatch");
            require(store->authorizeChunk(first, first->address, first->length).allow,
                    "replacement changed admitted operation");
            store->completeOperation(first);
        });

        run("A06 shared descriptors revoke independently", [] {
            std::unique_ptr<Store> store(new Store());
            installMany(*store, 2);
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            for (unsigned index = 0; index < 2; ++index) {
                uint64_t base = 0x10000 + uint64_t(index + 1) * 0x1000;
                auto operation = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                        base, 256);
                NativeGuard native(index + 1, 1, base, 0x1000, 1, true);
                require(engine.trySubmit(operation, native, [](const Decision &) {}) ==
                        SubmitResult::Accepted, "shared descriptor admit failed");
                port.runAll();
            }
            std::string error;
            require(engine.revokeGrant(2001, 1, &error), error);
            port.runAll();
            uint64_t firstBase = 0x10000 + 0x1000;
            uint64_t secondBase = 0x10000 + 0x2000;
            auto denied = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                    firstBase, 256);
            NativeGuard deniedGuard(1, 1, firstBase, 0x1000, 1, true);
            require(engine.trySubmit(denied, deniedGuard, [](const Decision &) {}) ==
                    SubmitResult::Denied, "revoked descriptor owner accepted");
            auto allowed = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                    secondBase, 256);
            NativeGuard allowedGuard(2, 1, secondBase, 0x1000, 1, true);
            require(engine.trySubmit(allowed, allowedGuard, [](const Decision &) {}) ==
                    SubmitResult::Accepted, "independent shared descriptor rejected");
            port.runAll();
        });

        run("A09 late metadata and new grant instance", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            auto old = begin(*store);
            bool oldAllowed = true;
            require(engine.trySubmit(old, guard(), [&](const Decision &decision) {
                        oldAllowed = decision.allow;
                    }) == SubmitResult::Accepted, "old submit failed");
            std::string error;
            require(engine.revokeGrant(2, 1, &error), error);
            port.runAll();
            GrantRecord replacement = *store->findGrant(2);
            replacement.grantId = 3;
            replacement.incarnation = 2;
            require(engine.installGrant(replacement, &error), error);
            port.runAll();
            require(!oldAllowed, "late metadata revived old grant");
            auto current = begin(*store);
            bool currentAllowed = false;
            require(engine.trySubmit(current, guard(), [&](const Decision &decision) {
                        currentAllowed = decision.allow;
                    }) == SubmitResult::Accepted, "new grant submit failed");
            port.runAll();
            require(currentAllowed && current->grantId == 3 &&
                    current->grantIncarnation == 2, "new instance not admitted");
        });

        run("A11 object retirement waits for full drain", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            std::string error;
            require(!store->retireObject({1, 1}, &error),
                    "active object retired");
            require(engine.revokeGrant(2, 1, &error), error);
            port.runAll();
            require(engine.revokeGrant(1, 1, &error), error);
            port.runAll();
            require(engine.drainComplete(2, 1, &error), error);
            require(engine.drainComplete(1, 1, &error), error);
            ObjectRecord replacement = *store->findObject({1, 1});
            require(store->retireObject({1, 1}, &error), error);
            replacement.instance.generation = 2;
            require(store->registerObject(replacement, &error), error);
            require(store->findObject({1, 2}) != nullptr,
                    "new object generation not registered");
        });

        run("A12 backpressure recovery and final drain", [] {
            std::unique_ptr<Store> store(new Store());
            installMany(*store, 33);
            FakeMetadataPort port;
            port.inflightLimit = 1;
            Engine engine(store.get(), &port);
            for (unsigned index = 0; index < 33; ++index) {
                uint64_t base = 0x10000 + uint64_t(index + 1) * 0x1000;
                auto operation = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                        base, 256);
                NativeGuard native(index + 1, 1, base, 0x1000, 1, true);
                engine.trySubmit(operation, native, [](const Decision &) {});
            }
            require(engine.backpressureCount() == 1, "missing backpressure");
            port.runAll();
            require(engine.pendingCount() == 0 && engine.missCount() == 0,
                    "backpressure did not drain");
            auto recovered = store->beginOperation({1, 2, 1}, LogicalOp::Read,
                    0x11000, 256);
            NativeGuard native(1, 1, 0x11000, 0x1000, 1, true);
            require(engine.trySubmit(recovered, native, [](const Decision &) {}) ==
                    SubmitResult::Accepted, "service did not recover");
            port.runAll();
        });

        run("F corrupt metadata is rejected", [] {
            auto store = freshStore();
            FakeMetadataPort port;
            Engine engine(store.get(), &port);
            auto operation = begin(*store);
            MetadataReference reference;
            require(store->metadataReference({1, 10, 1}, {1, 1}, reference),
                    "reference missing");
            port.memory[reference.address] = std::vector<uint8_t>(MetadataSlotBytes, 0xff);
            bool allowed = true;
            require(engine.trySubmit(operation, guard(), [&](const Decision &decision) {
                        allowed = decision.allow;
                    }) == SubmitResult::Accepted, "submit failed");
            port.runAll();
            require(!allowed, "corrupt metadata admitted");
        });

        std::cout << "AUTH_ENGINE=PASS\n";
        return 0;
    } catch (const std::exception &error) {
        std::cerr << "AUTH_ENGINE=FAIL reason=\"" << error.what() << "\"\n";
        return 1;
    }
}
