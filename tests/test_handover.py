import copy
import json
import tempfile
import unittest
from pathlib import Path

from museum_update import handover as h
from museum_update.errors import StateError

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "inputs" / "handover-east-hall.json"


class HandoverMatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = h.load_fixture(FIXTURE)

    def test_baseline_matrix_matches_evidence_bound_roles(self) -> None:
        matrix = h.capability_matrix(self.fixture, 0)
        by_id = {m["machine_id"]: m for m in matrix["machines"]}

        jia_bib = by_id["JIA"]["capabilities"][h.BIBLIOGRAPHY]
        yi_seal = by_id["YI"]["capabilities"][h.SEAL]
        jia_seal = by_id["JIA"]["capabilities"][h.SEAL]
        yi_bib = by_id["YI"]["capabilities"][h.BIBLIOGRAPHY]

        self.assertTrue(jia_bib["allowed"])
        self.assertEqual(jia_bib["evidence"][0]["source_receipt_id"], "R-JIA-BOOT-0001")
        self.assertIn("APR-EH-JIA-BIB-202612", jia_bib["approval_ids"])
        self.assertTrue(yi_seal["allowed"])
        self.assertEqual(yi_seal["evidence"][0]["source_receipt_id"], "R-YI-BOOT-0002")

        self.assertFalse(jia_seal["allowed"])
        self.assertTrue(any("not-proven" in r for r in jia_seal["reasons"]))
        self.assertTrue(any("PRESET-JIA-SEAL-01" in r for r in jia_seal["reasons"]))
        self.assertFalse(yi_bib["allowed"])
        self.assertEqual(
            by_id["JIA"]["capabilities"][h.BIBLIOGRAPHY]["legacy_order_ids"],
            ["OLD-FUNC-JIA-BIB-202611"],
        )

    def test_legacy_order_and_inactive_preset_cannot_create_current_capacity(self) -> None:
        fixture = copy.deepcopy(self.fixture)
        fixture["machines"] = [
            {
                "id": "GHOST",
                "label": "只有旧单和预置件的台",
                "position": "旧工位",
                "port": "tcp://127.0.0.1:1",
                "serial": "GHOST-1",
                "runtime_state": "active",
                "boot_receipt": {"receipt_id": "R-GHOST-OLD", "result": "pass"},
                "current_summary_id": "SUM-EMPTY",
                "read_summaries": [
                    {
                        "id": "SUM-EMPTY",
                        "observed_beat": 0,
                        "source_receipt_id": "R-GHOST-OLD",
                        "findings": {},
                    }
                ],
                "approvals": [],
                "legacy_function_orders": [
                    {"id": "OLD-GHOST-BIB", "function": h.BIBLIOGRAPHY}
                ],
                "preset_components": [
                    {
                        "id": "PRESET-GHOST-BIB",
                        "function": h.BIBLIOGRAPHY,
                        "installed": True,
                        "activated": False,
                    }
                ],
                "reader_ids": [],
                "work_position_ids": [],
                "windows": [{"start": 0, "end": 10}],
            }
        ]
        matrix = h.capability_matrix(fixture, 0)
        cap = matrix["machines"][0]["capabilities"][h.BIBLIOGRAPHY]
        self.assertFalse(cap["allowed"])
        self.assertTrue(any("没有正在生效" in r for r in cap["reasons"]))
        self.assertEqual(cap["legacy_order_ids"], ["OLD-GHOST-BIB"])

    def test_rollback_loses_seal_and_request_waits_for_real_device(self) -> None:
        rolled_back = h.with_yi_rollback(self.fixture, at_beat=2)
        matrix = h.capability_matrix(rolled_back, 2)
        yi = next(m for m in matrix["machines"] if m["machine_id"] == "YI")
        seal = yi["capabilities"][h.SEAL]
        self.assertFalse(seal["allowed"])
        self.assertTrue(any("真实回退" in r for r in seal["reasons"]))

        blocked = h.plan_simple_handover(
            rolled_back,
            {"id": "REQ-ROLLBACK", "bundle_id": "SET-BASE-JIA-YI", "start_beat": 2},
        )
        self.assertEqual(blocked["status"], "blocked")
        self.assertTrue(any("YI" in e and h.SEAL in e for e in blocked["validation_errors"]))

        routed = h.plan_simple_handover(
            rolled_back,
            {
                "id": "REQ-ROLLBACK-WAIT",
                "bundle_id": "SET-JIA-BEI-WAIT",
                "start_beat": 2,
                "role_earliest_beat": {h.SEAL: 6},
            },
        )
        self.assertEqual(routed["status"], "scheduled", routed["validation_errors"])
        seal_op = next(o for o in routed["operations"] if o["id"].endswith("-SEAL"))
        self.assertEqual((seal_op["start"], seal_op["end"]), (6, 8))
        self.assertEqual(seal_op["machine_ids"], ["BEI"])
        self.assertEqual(routed["pickup_issued_at_beat"], 11)


class HandoverPlanningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = h.load_fixture(FIXTURE)

    def test_simple_valid_handover_schedules_distinct_heads_and_delivery(self) -> None:
        plan = h.plan_simple_handover(self.fixture, {"id": "REQ-SIMPLE"})
        self.assertEqual(plan["status"], "scheduled", plan["validation_errors"])
        self.assertEqual(plan["pickup_issued_at_beat"], 8)
        readers = {r for op in plan["operations"] for r in op["resource_ids"] if "READER" in r or r.startswith("RD-")}
        self.assertIn("RD-JIA-BIB", readers)
        self.assertIn("RD-YI-SEAL", readers)
        self.assertEqual(len(plan["protection_sessions"]), 1)
        continuity_input = {"requests": {"REQ-SIMPLE": {}}, "protection_sessions": plan["protection_sessions"], "allocations": [], "events": []}
        # The planner itself guarantees one contiguous session interval.
        session = plan["protection_sessions"][0]
        self.assertEqual((session["start_beat"], session["end_beat"]), (0, 8))

    def test_sequential_method_b_occupies_one_set_and_defers_new_delivery(self) -> None:
        plan = h.plan_sequential_shared(
            self.fixture,
            {"id": "REQ-B", "old_wrapup_duration": 6, "new_credential_beat": 4},
        )
        self.assertEqual(plan["status"], "scheduled", plan["validation_errors"])
        self.assertEqual(plan["strategy"], "sequential_protected_shared")
        self.assertEqual(plan["old_wrapup_end_beat"], 6)
        self.assertEqual(plan["new_shift_start_beat"], 6)
        self.assertEqual(plan["pickup_issued_at_beat"], 12)
        self.assertIn("RD-JIA-BIB", plan["occupancy"])
        self.assertIn("RD-YI-SEAL", plan["occupancy"])
        self.assertEqual(plan["occupancy"]["RD-JIA-BIB"]["busy_beats"], 8)
        self.assertEqual(plan["occupancy"]["RD-YI-SEAL"]["busy_beats"], 9)
        session = plan["protection_sessions"][0]
        self.assertEqual(session["start_beat"], 0)
        self.assertEqual(session["end_beat"], 12)
        # Old and new intervals on each physical head are contiguous, not overlapping.
        self.assertEqual(
            [(i["start"], i["end"]) for i in plan["occupancy"]["RD-JIA-BIB"]["intervals"]],
            [(0, 6), (6, 8)],
        )

    def test_parallel_method_a_uses_two_disjoint_sets_and_fails_without_second_set(self) -> None:
        plan = h.plan_parallel_two_sets(
            self.fixture,
            {"id": "REQ-A", "new_credential_beat": 0},
        )
        self.assertEqual(plan["status"], "scheduled", plan["validation_errors"])
        self.assertEqual(len(plan["protection_sessions"]), 2)
        self.assertLess(plan["pickup_issued_at_beat"], h.plan_sequential_shared(
            self.fixture,
            {"id": "REQ-B-COMPARE", "old_wrapup_duration": 6, "new_credential_beat": 4},
        )["pickup_issued_at_beat"])

        missing = h.plan_parallel_two_sets(
            self.fixture,
            {"id": "REQ-A-MISSING", "new_bundle_id": "SET-DOES-NOT-EXIST"},
        )
        self.assertEqual(missing["status"], "waiting_resources")
        self.assertTrue(any("缺少完整工具套" in e for e in missing["validation_errors"]))

        overlap = h.plan_parallel_two_sets(
            self.fixture,
            {
                "id": "REQ-A-OVERLAP",
                "old_bundle_id": "SET-BASE-JIA-YI",
                "new_bundle_id": "SET-BASE-JIA-YI",
            },
        )
        self.assertEqual(overlap["status"], "blocked")
        self.assertTrue(any("共享资源" in e for e in overlap["validation_errors"]))

    def test_shared_material_head_with_simultaneous_requirement_is_impossible(self) -> None:
        mutated = h.with_yi_restored_shared_material(self.fixture, at_beat=6)
        matrix = h.capability_matrix(mutated, 6)
        shared = next(d for d in matrix["physical_devices"] if d["physical_device_id"] == "DEV-AB-SHARED-ONE-HEAD")
        self.assertEqual(shared["machine_ids"], ["JIA", "YI"])
        self.assertTrue(shared["shared"])
        self.assertEqual(matrix["unique_verification_device_count"], 6)

        plan = h.plan_ab_simultaneous_conflict(mutated, at_beat=6)
        self.assertEqual(plan["status"], "blocked")
        self.assertTrue(any("RD-AB-SHARED" in e and "同时占用" in e for e in plan["validation_errors"]))
        self.assertEqual(plan["protection_sessions"], [])

    def test_same_material_number_with_distinct_physical_heads_is_not_one_device(self) -> None:
        fixture = copy.deepcopy(self.fixture)
        readers = {r["id"]: r for r in fixture["readers"]}
        readers["RD-JIA-BIB"]["material_no"] = "MAT-AB-DUPLICATE-CODE"
        readers["RD-YI-SEAL"]["material_no"] = "MAT-AB-DUPLICATE-CODE"
        matrix = h.capability_matrix(fixture, 0)
        heads = [
            d for d in matrix["physical_devices"]
            if d["physical_device_id"] in {"DEV-JIA-BIB-HEAD", "DEV-YI-SEAL-HEAD"}
        ]
        self.assertEqual(len(heads), 2)
        self.assertTrue(all(not device["shared"] for device in heads))
        self.assertEqual({device["material_nos"][0] for device in heads}, {"MAT-AB-DUPLICATE-CODE"})


class HandoverLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "handover"
        self.store = h.HandoverStore(self.root)
        self.fixture = h.load_fixture(FIXTURE)
        self.state = h.initialize_ledger(self.store, self.fixture, force=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def reload_state(self) -> dict:
        return h.HandoverStore(self.root).load()

    def test_pickup_requires_valid_hall_signature_and_reopen_trace(self) -> None:
        plan = h.plan_simple_handover(self.fixture, {"id": "REQ-LEDGER"})
        h.register_plan_request(self.store, self.state, plan)

        with self.assertRaises(StateError):
            h.issue_pickup_orders(self.store, self.state, "REQ-LEDGER", beat=7)

        h.record_custody(
            self.store, self.state, "VOL-SIMPLE-1",
            to_holder="JIA", beat=0, action="甲台验书目",
        )
        h.record_custody(
            self.store, self.state, "VOL-SIMPLE-1",
            to_holder="YI", beat=3, action="乙台核封签",
        )
        h.sign_hall(self.store, self.state, "REQ-LEDGER", signer="厅方值班长-秦", beat=6)
        self.assertTrue(h.verify_hall_signature(self.state, "REQ-LEDGER"))
        orders = h.issue_pickup_orders(self.store, self.state, "REQ-LEDGER", beat=8)
        self.assertEqual([o["volume_id"] for o in orders], ["VOL-SIMPLE-1"])
        continuity = h.verify_protection_continuity(self.state, "REQ-LEDGER")
        self.assertTrue(continuity["ok"], continuity)

        reopened = self.reload_state()
        self.assertTrue(h.verify_hall_signature(reopened, "REQ-LEDGER"))
        self.assertEqual(
            h.custody_at(reopened, 2, "VOL-SIMPLE-1")["VOL-SIMPLE-1"]["holder_at_beat"],
            "JIA",
        )
        self.assertEqual(
            h.custody_at(reopened, 4, "VOL-SIMPLE-1")["VOL-SIMPLE-1"]["holder_at_beat"],
            "YI",
        )
        self.assertEqual(
            reopened["pickup_orders"]["PO-REQ-LEDGER-VOL-SIMPLE-1"]["status"],
            "issued",
        )

    def test_unpermitted_volume_gets_no_pickup_order(self) -> None:
        fixture = copy.deepcopy(self.fixture)
        fixture["volumes"][4]["identity_permitted"] = False
        store = h.HandoverStore(Path(self.tmp.name) / "bad")
        state = h.initialize_ledger(store, fixture, force=True)
        plan = h.plan_simple_handover(fixture, {"id": "REQ-BAD"})
        h.register_plan_request(store, state, plan)
        h.sign_hall(store, state, "REQ-BAD", beat=6)
        orders = h.issue_pickup_orders(store, state, "REQ-BAD", beat=8)
        self.assertEqual(orders, [])
        self.assertNotIn("PO-REQ-BAD-VOL-SIMPLE-1", state["pickup_orders"])

    def test_protection_gap_is_detected_after_tampering(self) -> None:
        plan = h.plan_sequential_shared(
            self.fixture,
            {"id": "REQ-GAP", "old_wrapup_duration": 6, "new_credential_beat": 4},
        )
        h.register_plan_request(self.store, self.state, plan)
        h.sign_hall(self.store, self.state, "REQ-GAP", beat=10)
        h.issue_pickup_orders(self.store, self.state, "REQ-GAP", beat=12)
        self.assertTrue(h.verify_protection_continuity(self.state, "REQ-GAP")["ok"])

        self.state["protection_sessions"][0]["end_beat"] = 1
        result = h.verify_protection_continuity(self.state, "REQ-GAP")
        self.assertFalse(result["ok"])
        self.assertTrue(result["gaps"])

    def test_custody_replay_tracks_old_unsigned_volumes_and_new_credential(self) -> None:
        one_set = copy.deepcopy(self.fixture)
        one_set["tool_sets"] = [
            s for s in one_set["tool_sets"] if s["id"] == "SET-BASE-JIA-YI"
        ]
        store = h.HandoverStore(Path(self.tmp.name) / "replay")
        state = h.initialize_ledger(store, one_set, force=True)
        request = {
            "id": "REQ-CUSTODY-REPLAY",
            "old_wrapup_duration": 5,
            "new_credential_beat": 4,
        }
        plan = h.plan_sequential_shared(one_set, request)
        self.assertEqual(plan["status"], "scheduled", plan["validation_errors"])
        h.register_plan_request(store, state, plan)

        moves = [
            ("VOL-OLD-1", "PROTECTED-HANDOVER-SET", 0, "老卷一凭原归属凭证进入交班"),
            ("VOL-OLD-2", "PROTECTED-HANDOVER-SET", 0, "老卷二凭原归属凭证进入交班"),
            ("VOL-NEW-1", "NEW-STORAGE", 4, "新证到达，新卷暂存"),
            ("VOL-NEW-2", "NEW-STORAGE", 4, "新证到达，新卷暂存"),
            ("VOL-NEW-1", "JIA", 5, "转入甲台读书目"),
            ("VOL-NEW-2", "JIA", 5, "转入甲台读书目"),
            ("VOL-NEW-1", "YI", 7, "转入乙台核封签"),
            ("VOL-NEW-2", "YI", 8, "转入乙台核封签"),
            ("VOL-OLD-1", "HALL-HANDOVER", 9, "老卷完成整体交班复核"),
            ("VOL-OLD-2", "HALL-HANDOVER", 9, "老卷完成整体交班复核"),
            ("VOL-NEW-1", "HALL-HANDOVER", 9, "新卷完成身份与封签复核"),
            ("VOL-NEW-2", "HALL-HANDOVER", 9, "新卷完成身份与封签复核"),
        ]
        for vid, holder, beat, action in moves:
            h.record_custody(store, state, vid, to_holder=holder, beat=beat, action=action)

        h.add_event(store, state, "new_credential_arrived", "刚来的新证 CRED-NEW-ARRIVE-1 已登记", beat=4)
        h.sign_hall(store, state, "REQ-CUSTODY-REPLAY", signer="厅方值班长-秦", beat=10)
        orders = h.issue_pickup_orders(store, state, "REQ-CUSTODY-REPLAY", beat=11)
        self.assertEqual(len(orders), 4)
        for vid in ("VOL-OLD-1", "VOL-OLD-2", "VOL-NEW-1", "VOL-NEW-2"):
            h.record_custody(store, state, vid, to_holder="PICKUP-DESK", beat=11, action="领取单已开，卷交领取部门")

        reopened = h.HandoverStore(store.root).load()
        at4 = h.custody_at(reopened, 4)
        self.assertEqual(at4["VOL-OLD-1"]["holder_at_beat"], "PROTECTED-HANDOVER-SET")
        self.assertEqual(at4["VOL-NEW-1"]["holder_at_beat"], "NEW-STORAGE")
        at8 = h.custody_at(reopened, 8)
        self.assertEqual(at8["VOL-NEW-1"]["holder_at_beat"], "YI")
        self.assertEqual(at8["VOL-NEW-2"]["holder_at_beat"], "YI")
        at11 = h.custody_at(reopened, 11)
        for vid in ("VOL-OLD-1", "VOL-OLD-2", "VOL-NEW-1", "VOL-NEW-2"):
            self.assertEqual(at11[vid]["holder_at_beat"], "PICKUP-DESK", vid)
        self.assertTrue(h.verify_protection_continuity(reopened, "REQ-CUSTODY-REPLAY")["ok"])


if __name__ == "__main__":
    unittest.main()
