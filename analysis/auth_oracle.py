#!/usr/bin/env python3
import argparse
import json
from collections import Counter

READ = 1
WRITE = 2
OPERATIONS = {"r": READ, "w": WRITE, "rw": READ | WRITE, "wr": READ | WRITE}


def contains(outer_offset, outer_length, inner_offset, inner_length):
    if inner_length == 0 or inner_offset < outer_offset:
        return False
    displacement = inner_offset - outer_offset
    return displacement <= outer_length and inner_length <= outer_length - displacement


class Oracle:
    def __init__(self):
        self.sessions = {}
        self.objects = {}
        self.native_index = {}
        self.descriptors = {}
        self.grants = {}
        self.operations = {}
        self.next_operation = 1

    def load(self, path):
        with open(path, encoding="utf-8") as source:
            for line_number, raw in enumerate(source, 1):
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                tokens = line.split()
                try:
                    kind = tokens[0]
                    if kind == "session" and len(tokens) in (7, 8):
                        if len(tokens) == 7:
                            local, peer, generation, tenant, subject, incarnation = [
                                int(value, 0) for value in tokens[1:]
                            ]
                            peer_node = 0
                        else:
                            local, peer, generation, peer_node, tenant, subject, incarnation = [
                                int(value, 0) for value in tokens[1:]
                            ]
                        key = (local, peer, generation, peer_node)
                        value = (tenant, subject, incarnation)
                        if key in self.sessions and self.sessions[key] != value:
                            raise ValueError("conflicting session binding")
                        self.sessions[key] = value
                    elif kind == "object" and len(tokens) in (8, 9):
                        object_id, generation, key, pd, base, length, native_incarnation = [
                            int(value, 0) for value in tokens[1:8]
                        ]
                        shared_alias = len(tokens) == 9 and tokens[8] == "shared_alias"
                        native_segment = len(tokens) == 9 and tokens[8] == "native_segment"
                        if len(tokens) == 9 and not shared_alias and not native_segment:
                            raise ValueError("invalid object mapping directive")
                        if native_segment and length != 0x10000:
                            raise ValueError("native segment must be 64 KiB")
                        if generation == 0 or native_incarnation == 0 or length == 0:
                            raise ValueError("invalid object")
                        if base + length > (1 << 64) - 1:
                            raise ValueError("object range overflow")
                        instance = (object_id, generation)
                        native = (key, pd)
                        if instance in self.objects:
                            raise ValueError("duplicate object instance")
                        aliases = self.native_index.get(native, [])
                        if aliases and not shared_alias and not native_segment:
                            raise ValueError("duplicate native mapping")
                        record = {
                            "object": instance,
                            "key": key,
                            "pd": pd,
                            "base": base,
                            "length": length,
                            "native_incarnation": native_incarnation,
                            "shared_alias": shared_alias,
                            "native_segment": native_segment,
                        }
                        for alias in aliases:
                            other = self.objects[alias]
                            if other["native_incarnation"] != native_incarnation:
                                raise ValueError("inconsistent native incarnation")
                            if native_segment:
                                if not other["native_segment"] or (
                                        base < other["base"] + other["length"]
                                        and other["base"] < base + length):
                                    raise ValueError("overlapping native segment")
                            elif not other["shared_alias"] or other["native_segment"] or any(
                                    other[field] != record[field] for field in ("base", "length")):
                                raise ValueError("inconsistent shared alias")
                        if not aliases:
                            for other in self.objects.values():
                                if other["pd"] == pd and base < other["base"] + other["length"] and other["base"] < base + length:
                                    raise ValueError("overlapping object")
                        self.objects[instance] = record
                        self.native_index.setdefault(native, []).append(instance)
                    elif kind == "descriptor" and len(tokens) >= 5 and (len(tokens) - 2) % 3 == 0:
                        descriptor_id = int(tokens[1], 0)
                        if descriptor_id in self.descriptors:
                            raise ValueError("descriptor is immutable")
                        intervals = []
                        for index in range(2, len(tokens), 3):
                            operations = OPERATIONS[tokens[index]]
                            offset = int(tokens[index + 1], 0)
                            length = int(tokens[index + 2], 0)
                            if length == 0 or offset + length > (1 << 64) - 1:
                                raise ValueError("invalid interval")
                            intervals.append((offset, length, operations))
                        self.descriptors[descriptor_id] = intervals
                    elif kind == "grant" and len(tokens) == 12:
                        values = [int(value, 0) for value in tokens[1:]]
                        grant = {
                            "id": values[0],
                            "incarnation": values[1],
                            "holder": (values[2], values[3], values[4]),
                            "object": (values[5], values[6]),
                            "descriptor": values[7],
                            "parent": values[8],
                            "parent_incarnation": values[9],
                            "delegable": bool(values[10]),
                            "active": True,
                        }
                        if grant["id"] in self.grants:
                            raise ValueError("grant id reuse")
                        if grant["holder"][2] == 0:
                            raise ValueError("invalid holder")
                        if grant["object"] not in self.objects or grant["descriptor"] not in self.descriptors:
                            raise ValueError("missing object or descriptor")
                        self.grants[grant["id"]] = grant
                    else:
                        raise ValueError("invalid directive")
                except (ValueError, KeyError) as error:
                    raise ValueError(f"line {line_number}: {error}") from error
        self.validate_grants()
        return self

    def validate_grants(self):
        active = Counter()
        for grant in self.grants.values():
            if grant["active"]:
                active[(grant["holder"], grant["object"])] += 1
            if grant["parent"] == 0:
                if grant["parent_incarnation"] != 0:
                    raise ValueError("root parent incarnation")
                continue
            parent = self.grants.get(grant["parent"])
            if parent is None or not parent["active"] or parent["incarnation"] != grant["parent_incarnation"]:
                raise ValueError("invalid parent instance")
            if not parent["delegable"] or parent["object"] != grant["object"]:
                raise ValueError("invalid delegation")
            for offset, length, operations in self.descriptors[grant["descriptor"]]:
                if not any(
                    operations & ~parent_operations == 0
                    and contains(parent_offset, parent_length, offset, length)
                    for parent_offset, parent_length, parent_operations in self.descriptors[parent["descriptor"]]
                ):
                    raise ValueError("descriptor exceeds parent")
        if any(count != 1 for count in active.values()):
            raise ValueError("multiple active grants for subject and object")

    def begin(self, session, operation, address, length):
        if len(session) == 3:
            session = (*session, 0)
        operation_id = self.next_operation
        self.next_operation += 1
        record = {
            "id": operation_id,
            "session": session,
            "subject": self.sessions.get(session),
            "op": operation,
            "address": address,
            "length": length,
            "state": "pending",
            "dependencies": [],
        }
        self.operations[operation_id] = record
        return record

    def admit(self, operation, guard):
        if operation["state"] != "pending":
            return False, "not pending"
        if operation["length"] == 0:
            operation["state"] = "denied"
            return False, "zero length"
        if self.sessions.get(operation["session"]) != operation["subject"]:
            operation["state"] = "denied"
            return False, "session binding"
        native_key = (guard["key"], guard["pd"])
        instances = self.native_index.get(native_key, [])
        if not guard.get("native_valid", False) or not instances:
            operation["state"] = "denied"
            return False, "native guard"
        selected = None
        grant = None
        first = self.objects[instances[0]]
        if first["native_segment"]:
            if guard["length"] != 0x200000 or operation["address"] < guard["base"]:
                operation["state"] = "denied"
                return False, "native mapping"
            slot = (operation["address"] - guard["base"]) >> 16
            if slot >= len(instances):
                operation["state"] = "denied"
                return False, "object range"
            instances = [instances[slot]]
        for instance in instances:
            record = self.objects[instance]
            if record["native_segment"]:
                if record["base"] != guard["base"] + (slot << 16):
                    operation["state"] = "denied"
                    return False, "native mapping"
            elif guard["base"] != record["base"] or guard["length"] != record["length"]:
                operation["state"] = "denied"
                return False, "native mapping"
            if guard.get("mapping_incarnation", 0) not in (0, record["native_incarnation"]):
                operation["state"] = "denied"
                return False, "native incarnation"
            candidates = [
                candidate for candidate in self.grants.values()
                if candidate["active"] and candidate["holder"] == operation["subject"]
                and candidate["object"] == instance
            ]
            if len(candidates) > 1:
                operation["state"] = "denied"
                return False, "grant selection"
            if candidates:
                selected = instance
                grant = candidates[0]
                break
        if selected is None:
            operation["state"] = "denied"
            return False, "grant selection"
        instance = selected
        record = self.objects[instance]
        if operation["address"] < record["base"]:
            operation["state"] = "denied"
            return False, "object underflow"
        offset = operation["address"] - record["base"]
        if not contains(0, record["length"], offset, operation["length"]):
            operation["state"] = "denied"
            return False, "object range"
        dependencies = []
        current = grant
        for _ in range(4):
            if not current["active"]:
                operation["state"] = "denied"
                return False, "inactive dependency"
            dependencies.append((current["id"], current["incarnation"]))
            if current["parent"] == 0:
                break
            parent = self.grants.get(current["parent"])
            if parent is None or parent["incarnation"] != current["parent_incarnation"]:
                operation["state"] = "denied"
                return False, "parent incarnation"
            current = parent
        else:
            operation["state"] = "denied"
            return False, "dependency depth"
        required = READ if operation["op"] == "read" else WRITE
        if not any(
            operations & required == required and contains(interval_offset, interval_length, offset, operation["length"])
            for interval_offset, interval_length, operations in self.descriptors[grant["descriptor"]]
        ):
            operation["state"] = "denied"
            return False, "descriptor coverage"
        operation["object"] = instance
        operation["grant"] = (grant["id"], grant["incarnation"])
        operation["dependencies"] = dependencies
        operation["state"] = "admitted"
        return True, ""

    def revoke(self, grant_id, incarnation):
        grant = self.grants[grant_id]
        if grant["incarnation"] != incarnation or not grant["active"]:
            return False
        grant["active"] = False
        return True

    def drain(self, grant_id, incarnation):
        grant = self.grants[grant_id]
        if grant["active"]:
            return False
        dependency = (grant_id, incarnation)
        return not any(
            operation["state"] == "admitted" and dependency in operation["dependencies"]
            for operation in self.operations.values()
        )

    def complete(self, operation):
        if operation["state"] == "admitted":
            operation["state"] = "completed"


def guard():
    return {"key": 9, "pd": 7, "base": 0x10000, "length": 0x10000, "mapping_incarnation": 1, "native_valid": True}


def self_test(oracle):
    operation = oracle.begin((1, 2, 1), "read", 0x11000, 256)
    assert oracle.admit(operation, guard())[0]
    assert len(operation["dependencies"]) == 2
    oracle.complete(operation)
    assert oracle.drain(2, 1) is False
    assert oracle.revoke(2, 1)
    assert oracle.drain(2, 1)
    assert not oracle.admit(oracle.begin((1, 2, 1), "read", 0x11000, 256), guard())[0]
    print("PASS oracle admission revoke drain")

    fresh = Oracle().load(CURRENT_CONFIG)
    assert not fresh.admit(fresh.begin((1, 2, 1), "write", 0x11000, 256), guard())[0]
    assert not fresh.admit(fresh.begin((1, 2, 1), "read", 0x1fff0, 17), guard())[0]
    assert fresh.admit(fresh.begin((1, 2, 1), "read", 0x1fff0, 16), guard())[0]
    assert not fresh.admit(fresh.begin((1, 2, 1), "read", 0x11000, 0), guard())[0]
    assert not fresh.admit(fresh.begin((1, 2, 99), "read", 0x11000, 256), guard())[0]
    print("PASS oracle permission boundary identity")

    assert fresh.revoke(1, 1)
    assert not fresh.admit(fresh.begin((1, 2, 1), "read", 0x11000, 256), guard())[0]
    print("PASS oracle parent revocation")
    print("AUTH_ORACLE_SELF_TEST=PASS")


def main():
    global CURRENT_CONFIG
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check-config", "self-test"])
    parser.add_argument("--config", default="configs/auth/semantic_v01.conf")
    args = parser.parse_args()
    CURRENT_CONFIG = args.config
    oracle = Oracle().load(args.config)
    if args.command == "check-config":
        print(json.dumps({
            "sessions": len(oracle.sessions),
            "objects": len(oracle.objects),
            "descriptors": len(oracle.descriptors),
            "grants": len(oracle.grants),
        }, sort_keys=True))
        print("AUTH_ORACLE_CONFIG=PASS")
    else:
        self_test(oracle)


if __name__ == "__main__":
    main()
