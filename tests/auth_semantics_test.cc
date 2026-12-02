#include <cstdint>
#include <functional>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

#include "../model/csrna/src/dev/rdma/auth_store.hh"

using namespace Auth;

namespace {

const char *configPath = "configs/auth/semantic_v01.conf";
const SessionKey session = {1, 2, 1};

void require(bool condition, const std::string &message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

std::unique_ptr<Store> freshStore() {
    std::unique_ptr<Store> store(new Store());
    std::string error;
    require(store->loadConfig(configPath, &error), error);
    return store;
}

NativeGuard guard() {
    return {9, 7, 0x10000, 0x10000, 1, true};
}

std::shared_ptr<Operation> begin(Store &store, LogicalOp op = LogicalOp::Read,
        uint64_t address = 0x11000, uint64_t length = 256) {
    return store.beginOperation(session, op, address, length);
}

void run(const std::string &name, const std::function<void()> &test) {
    test();
    std::cout << "PASS " << name << "\n";
}

} // namespace

int main(int argc, char **argv) {
    if (argc > 1) {
        configPath = argv[1];
    }
    try {
        run("A00 config load", [] {
            auto store = freshStore();
            require(store->sessionCount() == 1, "session count");
            require(store->objectCount() == 1, "object count");
            require(store->grantCount() == 2, "grant count");
        });

        run("A01 valid read and dependency snapshot", [] {
            auto store = freshStore();
            auto operation = begin(*store);
            require(store->admit(operation, guard()).allow, "valid read denied");
            require(operation->dependencies.size() == 2, "dependency depth");
            require(store->activeOperationCount() == 1, "active count");
            store->completeOperation(operation);
            require(store->activeOperationCount() == 0, "completion count");
        });

        run("A01 unknown session cannot borrow identity", [] {
            auto store = freshStore();
            auto operation = store->beginOperation({1, 2, 99}, LogicalOp::Read,
                    0x11000, 256);
            require(!store->admit(operation, guard()).allow, "unknown session allowed");
        });

        run("A02 zero length and exact boundaries", [] {
            auto store = freshStore();
            require(!store->admit(begin(*store, LogicalOp::Read, 0x11000, 0),
                        guard()).allow, "zero length allowed");
            require(store->admit(begin(*store, LogicalOp::Read, 0x1fff0, 16),
                        guard()).allow, "legal final byte denied");
            require(!store->admit(begin(*store, LogicalOp::Read, 0x1fff0, 17),
                        guard()).allow, "one byte overflow allowed");
            require(!store->admit(begin(*store, LogicalOp::Read, 0x9000, 256),
                        guard()).allow, "start underflow allowed");
            require(!store->admit(begin(*store, LogicalOp::Read,
                        UINT64_MAX - 1, 8), guard()).allow, "wrap allowed");
        });

        run("A02 holes cannot be merged", [] {
            auto store = freshStore();
            std::string error;
            require(store->revokeGrant(2, 1, &error), error);
            GrantRecord holed = *store->findGrant(2);
            holed.grantId = 3;
            holed.descriptorId = 4;
            require(store->createGrant(holed, &error), error);
            require(store->admit(begin(*store, LogicalOp::Read, 0x10000, 4096),
                        guard()).allow, "first interval denied");
            require(store->admit(begin(*store, LogicalOp::Read, 0x12000, 4096),
                        guard()).allow, "second interval denied");
            require(!store->admit(begin(*store, LogicalOp::Read, 0x11000, 4096),
                        guard()).allow, "hole access allowed");
            require(!store->admit(begin(*store, LogicalOp::Read, 0x10000, 12288),
                        guard()).allow, "intervals merged for one request");
        });

        run("A03 operation permission and native guard", [] {
            auto store = freshStore();
            require(!store->admit(begin(*store, LogicalOp::Write), guard()).allow,
                    "write exceeded read-only grant");
            NativeGuard invalid = guard();
            invalid.nativeValid = false;
            require(!store->admit(begin(*store), invalid).allow,
                    "invalid native guard allowed");
            NativeGuard wrongKey = guard();
            wrongKey.key = 10;
            require(!store->admit(begin(*store), wrongKey).allow,
                    "wrong native key allowed");
            NativeGuard wrongRange = guard();
            wrongRange.length = 0x2000;
            require(!store->admit(begin(*store), wrongRange).allow,
                    "native mapping mismatch allowed");
        });

        run("A04 delegation cannot expand permissions", [] {
            auto store = freshStore();
            std::string error;
            require(store->revokeGrant(2, 1, &error), error);
            GrantRecord child = *store->findGrant(2);
            child.grantId = 3;
            child.parentId = 1;
            child.descriptorId = 1;
            require(store->createGrant(child), "valid subset was rejected");
            GrantRecord expanded = child;
            expanded.grantId = 4;
            expanded.parentId = 3;
            expanded.descriptorId = 1;
            expanded.delegable = true;
            require(!store->createGrant(expanded, &error),
                    "child delegation expanded a non-delegable parent");
        });

        run("A04 parent replacement invalidates child", [] {
            auto store = freshStore();
            std::string error;
            require(store->revokeGrant(1, 1, &error), error);
            require(!store->admit(begin(*store), guard()).allow,
                    "child survived parent instance replacement");
        });

        run("A07 A08 revoke separates commit and drain", [] {
            auto store = freshStore();
            auto operation = begin(*store);
            require(store->admit(operation, guard()).allow, "initial admit");
            std::string error;
            require(store->revokeGrant(2, 1, &error), error);
            require(!store->drainComplete(2, 1, &error),
                    "drain completed with active operation");
            require(store->authorizeChunk(operation, 0x11000, 256).allow,
                    "admitted snapshot was revoked retroactively");
            require(!store->admit(begin(*store), guard()).allow,
                    "new operation admitted after revoke");
            store->completeOperation(operation);
            require(store->drainComplete(2, 1, &error), error);
            require(store->isDrainComplete(2, 1), "drain state missing");
        });

        run("A08 packet completion is not logical completion", [] {
            auto store = freshStore();
            auto operation = store->beginOperation(session, LogicalOp::Read,
                    0x10000, 8192);
            require(store->admit(operation, guard()).allow, "initial admit");
            require(store->authorizeChunk(operation, 0x10000, 4096).allow,
                    "first packet denied");
            require(store->authorizeChunk(operation, 0x11000, 4096).allow,
                    "second packet lost admitted snapshot");
            require(!store->authorizeChunk(operation, 0x12000, 1).allow,
                    "packet expanded logical operation");
            store->completeOperation(operation);
            require(!store->authorizeChunk(operation, 0x11000, 4096).allow,
                    "completed operation accepted another packet");
        });

        run("A09 reauthorization uses a new grant instance", [] {
            auto store = freshStore();
            std::string error;
            require(store->revokeGrant(2, 1, &error), error);
            GrantRecord replacement = *store->findGrant(2);
            replacement.grantId = 3;
            replacement.incarnation = 2;
            require(store->createGrant(replacement, &error), error);
            auto operation = begin(*store);
            require(store->admit(operation, guard()).allow,
                    "new grant instance denied");
            require(operation->grantId == 3 && operation->grantIncarnation == 2,
                    "operation retained stale grant instance");
        });

        run("A10 reset preserves only admitted snapshot cleanup", [] {
            auto store = freshStore();
            auto operation = begin(*store);
            require(store->admit(operation, guard()).allow, "initial admit");
            store->resetSession(session);
            require(store->sessionCount() == 0, "session survived reset");
            require(store->authorizeChunk(operation, 0x11000, 256).allow,
                    "old snapshot could not clean up");
            require(!store->admit(begin(*store), guard()).allow,
                    "reset session admitted a new operation");
            store->completeOperation(operation);
            require(store->activeOperationCount() == 0, "reset completion leak");
        });

        run("A10 local QP reset clears every peer binding", [] {
            auto store = freshStore();
            require(store->bindSubject({1, 3, 1}, {1, 10, 1}),
                    "second peer binding");
            store->resetLocalQpn(1);
            require(store->sessionCount() == 0, "peer binding survived QP reset");
            require(!store->admit(begin(*store), guard()).allow,
                    "operation admitted after local QP reset");
        });

        run("A11 overlapping objects and immutable descriptors", [] {
            auto store = freshStore();
            ObjectRecord alias = *store->findObject({1, 1});
            alias.instance = {2, 1};
            alias.native.key = 11;
            alias.native.base = 0x18000;
            std::string error;
            require(!store->registerObject(alias, &error),
                    "unregistered overlapping object allowed");
            PermissionDescriptor descriptor;
            descriptor.descriptorId = 1;
            descriptor.intervals = {{0, 4096, PermissionRead}};
            require(!store->registerDescriptor(descriptor, &error),
                    "descriptor was modified in place");
        });

        run("A04 dependency depth four and five", [] {
            auto store = freshStore();
            GrantRecord parent = *store->findGrant(2);
            parent.parentId = 1;
            parent.parentIncarnation = 1;
            parent.delegable = true;
            for (uint64_t id = 3; id <= 6; ++id) {
                parent.grantId = id;
                parent.holder.subjectId = 20 + id;
                parent.incarnation = 1;
                std::string error;
                require(store->createGrant(parent, &error), error);
                parent.parentId = id;
            }
            SessionKey depthFour = {30, 2, 1};
            SessionKey depthFive = {31, 2, 1};
            SubjectInstance four = {1, 25, 1};
            SubjectInstance five = {1, 26, 1};
            require(store->bindSubject(depthFour, four), "depth four binding");
            require(store->bindSubject(depthFive, five), "depth five binding");
            require(store->admit(store->beginOperation(depthFour, LogicalOp::Read,
                        0x11000, 256), guard()).allow, "depth four denied");
            require(!store->admit(store->beginOperation(depthFive, LogicalOp::Read,
                        0x11000, 256), guard()).allow, "depth five allowed");
        });

        run("A12 explicit shared aliases retain per-object grants", [] {
            Store store;
            std::string error;
            for (uint32_t id = 1; id <= 2; ++id) {
                ObjectRecord object;
                object.instance = {id, 1};
                object.native = {9, 7, 0x10000, 0x10000, 1};
                object.sharedAlias = true;
                require(store.registerObject(object, &error), error);
            }
            ObjectRecord implicit = *store.findObject({2, 1});
            implicit.instance = {3, 1};
            implicit.sharedAlias = false;
            require(!store.registerObject(implicit, &error),
                    "implicit shared alias allowed");
            PermissionDescriptor descriptor;
            descriptor.descriptorId = 1;
            descriptor.intervals = {{0, 0x10000, PermissionRead}};
            require(store.registerDescriptor(descriptor, &error), error);
            for (uint32_t id = 1; id <= 2; ++id) {
                GrantRecord root;
                root.grantId = id;
                root.incarnation = 1;
                root.holder = {1, 1, 1};
                root.object = {id, 1};
                root.descriptorId = 1;
                root.delegable = true;
                require(store.createGrant(root, &error), error);
                GrantRecord leaf = root;
                leaf.grantId = id + 2;
                leaf.holder = {1, id == 1 ? 2U : 10U, 1};
                leaf.parentId = id;
                leaf.parentIncarnation = 1;
                leaf.delegable = false;
                require(store.createGrant(leaf, &error), error);
            }
            require(store.bindSubject(session, {1, 2, 1}), "first subject");
            SessionKey secondSession = {2, 2, 1};
            require(store.bindSubject(secondSession, {1, 10, 1}), "second subject");
            auto firstOperation = begin(store);
            auto first = store.admit(firstOperation, guard());
            require(first.allow, "first alias grant denied");
            auto secondOperation = store.beginOperation(secondSession, LogicalOp::Read,
                    0x11000, 256);
            auto second = store.admit(secondOperation, guard());
            require(second.allow && secondOperation->object.objectId == 2,
                    "second subject selected the wrong alias");
            store.completeOperation(firstOperation);
            store.completeOperation(secondOperation);
            require(store.revokeGrant(4, 1, &error), error);
            require(!store.admit(store.beginOperation(secondSession, LogicalOp::Read,
                            0x11000, 256), guard()).allow,
                    "revoked alias remained accessible");
            auto surviving = begin(store);
            require(store.admit(surviving, guard()).allow,
                    "alias revocation affected another object");
            store.completeOperation(surviving);
            for (uint64_t id : {2UL, 4UL}) {
                const GrantRecord *grant = store.findGrant(id);
                if (grant->active) {
                    require(store.revokeGrant(id, 1, &error), error);
                }
                require(store.drainComplete(id, 1, &error), error);
            }
            require(store.retireObject({2, 1}, &error), error);
            auto remaining = begin(store);
            require(store.admit(remaining, guard()).allow,
                    "retiring an alias removed the surviving native mapping");
            store.completeOperation(remaining);
        });

        run("A13 native segments use real address and reject cross-object access", [] {
            Store store;
            std::string error;
            for (uint32_t id = 1; id <= 2; ++id) {
                ObjectRecord object;
                object.instance = {id, 1};
                object.native = {9, 7, 0x200000 + uint64_t(id - 1) * 0x10000,
                    0x10000, 1};
                object.nativeSegment = true;
                require(store.registerObject(object, &error), error);
            }
            PermissionDescriptor descriptor;
            descriptor.descriptorId = 1;
            descriptor.intervals = {{0, 0x10000, PermissionRead | PermissionWrite}};
            require(store.registerDescriptor(descriptor, &error), error);
            for (uint32_t id = 1; id <= 2; ++id) {
                GrantRecord root;
                root.grantId = id;
                root.incarnation = 1;
                root.holder = {1, 1, 1};
                root.object = {id, 1};
                root.descriptorId = 1;
                root.delegable = true;
                require(store.createGrant(root, &error), error);
                GrantRecord leaf = root;
                leaf.grantId = id + 2;
                leaf.holder = {1, 2, 1};
                leaf.parentId = id;
                leaf.parentIncarnation = 1;
                require(store.createGrant(leaf, &error), error);
            }
            require(store.bindSubject(session, {1, 2, 1}), "segment subject");
            NativeGuard mr = {9, 7, 0x200000, 0x200000, 1, true};
            auto first = store.beginOperation(session, LogicalOp::Read, 0x200040, 64);
            require(store.admit(first, mr).allow && first->object.objectId == 1,
                    "first segment not selected");
            auto second = store.beginOperation(session, LogicalOp::Read, 0x210040, 64);
            Decision secondDecision = store.admit(second, mr);
            require(secondDecision.allow && second->object.objectId == 2,
                    "second segment not selected: " + secondDecision.reason);
            auto crossing = store.beginOperation(session, LogicalOp::Read, 0x20ffc0, 128);
            require(!store.admit(crossing, mr).allow, "cross-segment request allowed");
            store.completeOperation(first);
            store.completeOperation(second);
        });

        std::cout << "AUTH_SEMANTICS=PASS\n";
        return 0;
    } catch (const std::exception &error) {
        std::cerr << "AUTH_SEMANTICS=FAIL reason=\"" << error.what() << "\"\n";
        return 1;
    }
}
