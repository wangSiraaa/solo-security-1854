"""Durable inter-museum handover pilot for the museum terminal simulator.

This module is deliberately independent of the A/B update state machine but uses
the same evidence-first discipline:

* a function is current-capable only when a real-machine read summary, its source
  pass receipt, and an effective approval all agree;
* legacy function orders are only old-shift handover evidence;
* inactive preset components cannot be counted as current capacity;
* resource accounting follows physical read heads/work positions, not station
  labels or material numbers alone;
* a hall signature is required before any pickup order;
* protection leases are persisted before work starts and must remain contiguous.

Time is represented by deterministic integer ``beats`` in the simulation.  A beat
may be interpreted as one maintenance minute; all intervals are half-open
``[start, end)``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .errors import StateError
from .security import canonical_json, sign_payload, verify_signature
from .store import utc_now

BIBLIOGRAPHY = "bibliography_read"
SEAL = "seal_check"
FUNCTIONS: Tuple[str, ...] = (BIBLIOGRAPHY, SEAL)
FUNCTION_LABELS = {
    BIBLIOGRAPHY: "验书目",
    SEAL: "核借件封签",
}

DEFAULT_STATE_DIR = Path(
    os.environ.get("MUSEUM_HANDOVER_STATE_DIR", Path.cwd() / "handover-state")
)


# ---------------------------------------------------------------------------
# Persistent ledger
# ---------------------------------------------------------------------------


class HandoverStore:
    """Atomic JSON state plus an append-only JSONL handover journal."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or DEFAULT_STATE_DIR).resolve()
        self.state_path = self.root / "handover-state.json"
        self.journal_path = self.root / "handover-journal.jsonl"

    def ensure_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def exists(self) -> bool:
        return self.state_path.is_file()

    def load(self) -> Dict[str, Any]:
        if not self.exists():
            raise FileNotFoundError(f"尚未初始化馆际交接状态: {self.state_path}")
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def save(self, state: Dict[str, Any]) -> None:
        self.ensure_dirs()
        state["saved_at"] = utc_now()
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.state_path)
        self._fsync_directory(self.root)

    def append_journal(self, event: Dict[str, Any]) -> None:
        self.ensure_dirs()
        line = json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n"
        with self.journal_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        flags = os.O_RDONLY
        try:
            fd = os.open(path, flags)
        except OSError:
            return
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def load_fixture(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    try:
        value = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise StateError(f"交接输入文件不存在: {p}") from exc
    except json.JSONDecodeError as exc:
        raise StateError(f"交接输入 JSON 无效 {p}: {exc}") from exc
    if not isinstance(value, dict):
        raise StateError(f"交接输入顶层必须是 JSON 对象: {p}")
    return value


def fixture_digest(fixture: Dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(fixture)).hexdigest()


def summary_digest(summary: Dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(
        canonical_json(summary.get("findings", {}))
    ).hexdigest()


def initialize_ledger(
    store: HandoverStore,
    fixture: Dict[str, Any],
    *,
    force: bool = False,
) -> Dict[str, Any]:
    if store.exists() and not force:
        raise StateError(f"交接状态已存在: {store.state_path}（重跑请使用 force）")
    store.ensure_dirs()
    if force:
        store.state_path.unlink(missing_ok=True)
        store.journal_path.unlink(missing_ok=True)

    volumes = {
        v["id"]: {
            **copy.deepcopy(v),
            "holder": v.get("initial_holder"),
            "pickup_order_id": None,
            "custody_history": [],
        }
        for v in fixture.get("volumes", [])
    }
    credentials = {c["id"]: copy.deepcopy(c) for c in fixture.get("credentials", [])}
    state: Dict[str, Any] = {
        "schema": "museum-handover-state/v1",
        "site": fixture.get("site", "东馆读件台"),
        "fixture_schema": fixture.get("schema"),
        "fixture_digest": fixture_digest(fixture),
        "fixture": copy.deepcopy(fixture),
        "clock": {"beat": 0},
        "next_seq": 1,
        "hall_signing_secret": secrets.token_hex(32),
        "events": [],
        "protection_sessions": [],
        "allocations": [],
        "custody_records": [],
        "volumes": volumes,
        "credentials": credentials,
        "requests": {},
        "signatures": {},
        "pickup_orders": {},
    }
    add_event(
        store,
        state,
        "ledger_initialized",
        "馆际交接试办台账已初始化；能力只认真机摘要、生效审批和物理资源。",
        beat=0,
        fixture_digest=state["fixture_digest"],
    )
    store.save(state)
    return state


def add_event(
    store: HandoverStore,
    state: Dict[str, Any],
    kind: str,
    message: str,
    *,
    beat: Optional[int] = None,
    **details: Any,
) -> Dict[str, Any]:
    seq = int(state.get("next_seq", 1))
    event = {
        "seq": seq,
        "at": utc_now(),
        "beat": int(state["clock"]["beat"] if beat is None else beat),
        "kind": kind,
        "message": message,
        "details": details,
    }
    state["next_seq"] = seq + 1
    state.setdefault("events", []).append(event)
    store.append_journal(event)
    return event


def set_beat(state: Dict[str, Any], beat: int) -> None:
    state["clock"]["beat"] = int(beat)


# ---------------------------------------------------------------------------
# Interval and evidence helpers
# ---------------------------------------------------------------------------


def interval_bounds(interval: Dict[str, Any]) -> Tuple[int, int]:
    start = interval.get("start", interval.get("from_beat"))
    end = interval.get("end", interval.get("to_beat"))
    if start is None or end is None:
        raise StateError(f"区间缺少起止拍: {interval}")
    return int(start), int(end)


def interval_contains(interval: Dict[str, int], beat: int) -> bool:
    start, end = interval_bounds(interval)
    return start <= int(beat) < end


def intervals_overlap(a: Dict[str, int], b: Dict[str, int]) -> bool:
    return max(int(a["start"]), int(b["start"])) < min(int(a["end"]), int(b["end"]))


def intervals_cover(intervals: Sequence[Dict[str, int]], start: int, end: int) -> bool:
    """Return whether one supplied interval covers [start, end)."""
    return any(
        int(w["start"]) <= int(start) and int(end) <= int(w["end"])
        for w in intervals
    )


def merge_intervals(intervals: Iterable[Dict[str, int]]) -> List[Dict[str, int]]:
    ordered = sorted(
        ({"start": int(i["start"]), "end": int(i["end"])} for i in intervals),
        key=lambda i: (i["start"], i["end"]),
    )
    merged: List[Dict[str, int]] = []
    for interval in ordered:
        if not merged or interval["start"] > merged[-1]["end"]:
            merged.append(dict(interval))
        else:
            merged[-1]["end"] = max(merged[-1]["end"], interval["end"])
    return merged


def _current_summary(machine: Dict[str, Any], at_beat: int) -> Optional[Dict[str, Any]]:
    summaries = [
        s
        for s in machine.get("read_summaries", [])
        if int(s.get("observed_beat", 0)) <= at_beat
    ]
    if not summaries:
        return None
    wanted = machine.get("current_summary_id")
    for summary in summaries:
        if summary.get("id") == wanted:
            return summary
    return max(summaries, key=lambda s: int(s.get("observed_beat", 0)))


def evaluate_capability(
    machine: Dict[str, Any],
    function: str,
    at_beat: int = 0,
    *,
    horizon: int = 32,
) -> Dict[str, Any]:
    """Evaluate one machine/function at a deterministic beat."""
    label = FUNCTION_LABELS.get(function, function)
    result: Dict[str, Any] = {
        "machine_id": machine["id"],
        "machine_label": machine.get("label", machine["id"]),
        "function": function,
        "function_label": label,
        "at_beat": int(at_beat),
        "allowed": False,
        "reasons": [],
        "evidence": [],
        "approval_ids": [],
        "windows": [],
        "legacy_order_ids": [
            o["id"]
            for o in machine.get("legacy_function_orders", [])
            if o.get("function") == function
        ],
    }

    boot = machine.get("boot_receipt") or {}
    summary = _current_summary(machine, at_beat)
    finding: Optional[Dict[str, Any]] = None
    if summary is None:
        result["reasons"].append("没有不晚于当前拍的实机读件摘要")
    else:
        finding = summary.get("findings", {}).get(function)
        if not isinstance(finding, dict):
            result["reasons"].append(f"实机摘要 {summary.get('id')} 未报告 {label}")
        elif finding.get("result") != "pass":
            result["reasons"].append(
                f"实机摘要 {summary.get('id')} 的{label}结果为 {finding.get('result')}"
            )
        else:
            source_receipt = summary.get("source_receipt_id")
            if (
                boot.get("receipt_id") != source_receipt
                or boot.get("result") != "pass"
            ):
                result["reasons"].append(
                    "读件摘要的来源开机回执缺失、机器不匹配或不是 pass"
                )
            else:
                result["evidence"].append(
                    {
                        "type": "real_machine_read_summary",
                        "summary_id": summary.get("id"),
                        "summary_digest": summary_digest(summary),
                        "source_receipt_id": source_receipt,
                        "boot_slot": boot.get("slot"),
                        "boot_generation": boot.get("generation"),
                        "observed_beat": summary.get("observed_beat"),
                    }
                )

    if machine.get("runtime_state") in {"rolled_back", "disabled", "retired"}:
        if function in machine.get("lost_functions", []):
            result["reasons"].append(
                f"机器已真实回退/停用，{label}能力已丢失：{machine.get('runtime_state')}"
            )

    approvals = [
        a
        for a in machine.get("approvals", [])
        if a.get("function") == function
        and a.get("status") == "effective"
        and interval_contains(a, at_beat)
    ]
    if not approvals:
        result["reasons"].append(f"第 {at_beat} 拍没有正在生效的{label}功能审批")
    else:
        result["approval_ids"] = [a["id"] for a in approvals]

    for component in machine.get("preset_components", []):
        supported = component.get("functions") or [component.get("function")]
        if function not in supported:
            continue
        if component.get("activated") is True:
            continue
        result["reasons"].append(
            f"预置组件 {component.get('id')} 已安装但未起用，不能提前计入现岗能力"
        )

    if not result["reasons"]:
        result["allowed"] = True
        approval_windows = [
            {"start": int(a["from_beat"]), "end": int(a["to_beat"]), "id": a["id"]}
            for a in approvals
        ]
        machine_windows = machine.get("windows", []) or [
            {"start": 0, "end": horizon}
        ]
        summary_start = int((summary or {}).get("observed_beat", at_beat))
        candidate = merge_intervals(machine_windows + approval_windows)
        result["windows"] = [
            {"start": max(int(w["start"]), summary_start), "end": int(w["end"])}
            for w in candidate
            if int(w["end"]) > max(int(w["start"]), summary_start)
        ]
    return result


def _resource_index(fixture: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    readers = {r["id"]: r for r in fixture.get("readers", [])}
    positions = {p["id"]: p for p in fixture.get("work_positions", [])}
    return readers, positions


def capability_matrix(fixture: Dict[str, Any], at_beat: int = 0) -> Dict[str, Any]:
    """Return per-machine ports, proven functions, approvals and windows."""
    horizon = int(fixture.get("horizon_beats", 32))
    readers, positions = _resource_index(fixture)
    machines: List[Dict[str, Any]] = []
    physical_devices: Dict[str, Dict[str, Any]] = {}

    for machine in fixture.get("machines", []):
        capabilities = {
            function: evaluate_capability(machine, function, at_beat, horizon=horizon)
            for function in FUNCTIONS
        }
        reader_records = [readers[r_id] for r_id in machine.get("reader_ids", []) if r_id in readers]
        position_records = [
            positions[p_id] for p_id in machine.get("work_position_ids", []) if p_id in positions
        ]
        device_ids: List[str] = []
        for reader in reader_records:
            device_id = reader.get("physical_device_id", reader["id"])
            device_ids.append(device_id)
            group = physical_devices.setdefault(
                device_id,
                {
                    "physical_device_id": device_id,
                    "material_nos": set(),
                    "reader_ids": set(),
                    "machine_ids": set(),
                    "capacity": int(reader.get("capacity", 1)),
                    "shared": False,
                },
            )
            group["material_nos"].add(reader.get("material_no", reader["id"]))
            group["reader_ids"].add(reader["id"])
            group["machine_ids"].add(machine["id"])
            group["shared"] = len(group["machine_ids"]) > 1
            group["capacity"] = min(group["capacity"], int(reader.get("capacity", 1)))

        machines.append(
            {
                "machine_id": machine["id"],
                "label": machine.get("label", machine["id"]),
                "position": machine.get("position"),
                "port": machine.get("port"),
                "serial": machine.get("serial"),
                "current_version": machine.get("current_version"),
                "runtime_state": machine.get("runtime_state", "active"),
                "capabilities": capabilities,
                "eligible_functions": [
                    f for f in FUNCTIONS if capabilities[f]["allowed"]
                ],
                "reader_ids": machine.get("reader_ids", []),
                "work_position_ids": machine.get("work_position_ids", []),
                "physical_device_ids": sorted(set(device_ids)),
                "connect_windows": machine.get("windows", []),
                "legacy_function_order_ids": [
                    o.get("id") for o in machine.get("legacy_function_orders", [])
                ],
            }
        )

    shared_devices = []
    for device in physical_devices.values():
        item = dict(device)
        item["material_nos"] = sorted(item["material_nos"])
        item["reader_ids"] = sorted(item["reader_ids"])
        item["machine_ids"] = sorted(item["machine_ids"])
        item["shared"] = len(item["machine_ids"]) > 1
        shared_devices.append(item)
    shared_devices.sort(key=lambda d: d["physical_device_id"])

    return {
        "schema": "museum-handover-matrix/v1",
        "site": fixture.get("site"),
        "at_beat": int(at_beat),
        "horizon_beats": horizon,
        "machines": machines,
        "physical_devices": shared_devices,
        "device_share_registry": copy.deepcopy(fixture.get("device_shares", [])),
        "station_count": len(machines),
        "unique_verification_device_count": len(shared_devices),
    }


def format_matrix_markdown(matrix: Dict[str, Any]) -> str:
    lines = [
        f"## 逐台能力与可接时段（第 {matrix['at_beat']} 拍）",
        "",
        "| 机器 | 位置 / 端口 | 验书目（真机证 + 生效审批） | 核封签（真机证 + 生效审批） | 读头/物理设备 | 可接时段 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for m in matrix["machines"]:
        def cell(function: str) -> str:
            cap = m["capabilities"][function]
            if cap["allowed"]:
                evidence = cap["evidence"][0]
                windows = ", ".join(
                    f"[{w['start']},{w['end']})" for w in cap["windows"]
                ) or "—"
                return (
                    f"✅ {evidence['summary_id']} / {evidence['source_receipt_id']}；"
                    f"审批 {', '.join(cap['approval_ids'])}；时段 {windows}"
                )
            return "⛔ " + "；".join(cap["reasons"])

        windows = ", ".join(
            f"[{w['start']},{w['end']})" for w in m["connect_windows"]
        )
        devices = ", ".join(m["physical_device_ids"])
        lines.append(
            f"| {m['label']} `{m['machine_id']}` | {m['position']}<br>`{m['port']}` | "
            f"{cell(BIBLIOGRAPHY)} | {cell(SEAL)} | `{devices}` | {windows} |"
        )
    lines.extend(
        [
            "",
            f"登记台数={matrix['station_count']}；按物理读头去重后的验卷设备数="
            f"{matrix['unique_verification_device_count']}。"
            " 同一物理读头被多台引用时只计一台；同一物料号本身不等于同一物理设备。",
        ]
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Planning and schedule validation
# ---------------------------------------------------------------------------


def get_tool_set(fixture: Dict[str, Any], bundle_id: str) -> Dict[str, Any]:
    for bundle in fixture.get("tool_sets", []):
        if bundle.get("id") == bundle_id:
            return bundle
    raise StateError(f"未知隔离工具套: {bundle_id}")


def _binding_resources(
    fixture: Dict[str, Any], bundle: Dict[str, Any], function: str
) -> Dict[str, Any]:
    binding = bundle.get("role_bindings", {}).get(function)
    if not binding:
        raise StateError(f"工具套 {bundle.get('id')} 缺少 {function} 角色绑定")
    readers, positions = _resource_index(fixture)
    reader = readers.get(binding["reader_id"])
    position = positions.get(binding["work_position_id"])
    if reader is None:
        raise StateError(f"工具套引用未知读头: {binding['reader_id']}")
    if position is None:
        raise StateError(f"工具套引用未知工作位: {binding['work_position_id']}")
    machine = next(
        (m for m in fixture.get("machines", []) if m["id"] == binding["machine_id"]),
        None,
    )
    if machine is None:
        raise StateError(f"工具套引用未知机器: {binding['machine_id']}")
    return {**binding, "reader": reader, "position": position, "machine": machine}


def _op(
    op_id: str,
    *,
    title: str,
    phase: str,
    start: int,
    end: int,
    functions: Sequence[str] = (),
    bundle_id: Optional[str] = None,
    resource_ids: Sequence[str] = (),
    machine_ids: Sequence[str] = (),
    volume_ids: Sequence[str] = (),
    note: str = "",
) -> Dict[str, Any]:
    if end < start:
        raise StateError(f"操作 {op_id} 的结束拍早于开始拍")
    return {
        "id": op_id,
        "title": title,
        "phase": phase,
        "start": int(start),
        "end": int(end),
        "functions": list(functions),
        "bundle_id": bundle_id,
        "resource_ids": list(resource_ids),
        "machine_ids": list(machine_ids),
        "volume_ids": list(volume_ids),
        "note": note,
    }


def _protection_session(
    request_id: str,
    bundle_id: str,
    *,
    start: int,
    end: int,
    resource_ids: Sequence[str],
    phase_intervals: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    return {
        "id": f"PROT-{request_id}-{bundle_id}",
        "request_id": request_id,
        "tool_set_id": bundle_id,
        "start_beat": int(start),
        "end_beat": int(end),
        "resource_ids": sorted(set(resource_ids)),
        "phase_intervals": [dict(p) for p in phase_intervals],
        "lock_persisted": False,
        "lock_event_seq": None,
    }


def _finalize_plan(
    fixture: Dict[str, Any], plan: Dict[str, Any]
) -> Dict[str, Any]:
    errors = validate_plan(fixture, plan)
    plan["validation_errors"] = errors
    plan["status"] = "scheduled" if not errors else "blocked"
    plan["occupancy"] = build_occupancy(plan)
    plan["timeline"] = [
        {
            "beat": op["start"],
            "end_beat": op["end"],
            "operation_id": op["id"],
            "phase": op["phase"],
            "title": op["title"],
            "resource_ids": op["resource_ids"],
        }
        for op in sorted(plan["operations"], key=lambda o: (o["start"], o["end"], o["id"]))
    ]
    return plan


def validate_plan(fixture: Dict[str, Any], plan: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    horizon = int(fixture.get("horizon_beats", 32))
    matrix_cache: Dict[int, Dict[str, Any]] = {}

    def matrix_at(beat: int) -> Dict[str, Any]:
        if beat not in matrix_cache:
            matrix_cache[beat] = capability_matrix(fixture, beat)
        return matrix_cache[beat]

    resource_busy: Dict[str, List[Dict[str, int]]] = {}
    for op in plan.get("operations", []):
        if op["start"] < 0 or op["end"] > horizon + 8:
            errors.append(f"{op['id']} 超出模拟时间范围")
        for function in op.get("functions", []):
            bundle_id = op.get("bundle_id")
            if not bundle_id:
                continue
            try:
                bundle = get_tool_set(fixture, bundle_id)
                binding = _binding_resources(fixture, bundle, function)
            except StateError as exc:
                errors.append(str(exc))
                continue
            at = int(op["start"])
            matrix = matrix_at(at)
            machine_row = next(
                (m for m in matrix["machines"] if m["machine_id"] == binding["machine_id"]),
                None,
            )
            if machine_row is None:
                errors.append(f"{op['id']} 找不到绑定机器 {binding['machine_id']}")
                continue
            cap = machine_row["capabilities"][function]
            if not cap["allowed"]:
                errors.append(
                    f"{op['id']} 需要 {function}（{FUNCTION_LABELS[function]}），但 "
                    f"{binding['machine_id']} 不具备现岗真机证：" + "；".join(cap["reasons"])
                )
            elif not intervals_cover(cap["windows"], op["start"], op["end"]):
                errors.append(
                    f"{op['id']} 的 [{op['start']},{op['end']}) 不在 "
                    f"{binding['machine_id']} {function} 可接时段 {cap['windows']} 内"
                )
            expected_resources = {binding["reader_id"], binding["work_position_id"]}
            if not expected_resources.issubset(set(op.get("resource_ids", []))):
                errors.append(
                    f"{op['id']} 未声明完整绑定资源 {sorted(expected_resources)}"
                )

        for resource_id in op.get("resource_ids", []):
            resource_busy.setdefault(resource_id, []).append(
                {"start": op["start"], "end": op["end"], "operation_id": op["id"]}
            )

    for resource_id, intervals in resource_busy.items():
        for a, b in zip(sorted(intervals, key=lambda x: x["start"]), sorted(intervals, key=lambda x: x["start"])[1:]):
            if intervals_overlap(a, b):
                errors.append(
                    f"资源 {resource_id} 被 {a['operation_id']} 与 {b['operation_id']} "
                    f"在 [{max(a['start'], b['start'])},{min(a['end'], b['end'])}) 同时占用"
                )

    if plan.get("require_simultaneous") and plan.get("simultaneous_functions"):
        starts = [
            op for op in plan["operations"]
            if any(f in plan["simultaneous_functions"] for f in op.get("functions", []))
        ]
        if not starts:
            errors.append("要求两项同时做，但计划中没有对应操作")
        else:
            common_start = max(op["start"] for op in starts)
            common_end = min(op["end"] for op in starts)
            if common_end <= common_start:
                errors.append("书目与封签操作没有共同重叠拍，不满足同时办理要求")

    return sorted(set(errors))


def build_occupancy(plan: Dict[str, Any]) -> Dict[str, Any]:
    raw: Dict[str, List[Dict[str, Any]]] = {}
    for op in plan.get("operations", []):
        for resource_id in op.get("resource_ids", []):
            raw.setdefault(resource_id, []).append(
                {"start": op["start"], "end": op["end"], "operation_id": op["id"]}
            )
    span_start = int(plan.get("start_beat", 0))
    span_end = int(
        plan.get(
            "pickup_issued_at_beat",
            max((op["end"] for op in plan.get("operations", [])), default=span_start),
        )
    )
    occupancy: Dict[str, Any] = {}
    for resource_id, intervals in raw.items():
        merged = merge_intervals(intervals)
        idle_intervals: List[Dict[str, int]] = []
        cursor = span_start
        for interval in merged:
            if int(interval["start"]) > cursor:
                idle_intervals.append({"start": cursor, "end": int(interval["start"])})
            cursor = max(cursor, int(interval["end"]))
        if cursor < span_end:
            idle_intervals.append({"start": cursor, "end": span_end})
        busy_beats = sum(i["end"] - i["start"] for i in merged)
        occupancy[resource_id] = {
            "resource_id": resource_id,
            "intervals": sorted(intervals, key=lambda i: (i["start"], i["end"])),
            "merged_busy_intervals": merged,
            "busy_beats": busy_beats,
            "planning_span": [span_start, span_end],
            "idle_intervals": idle_intervals,
            "idle_beats": sum(i["end"] - i["start"] for i in idle_intervals),
        }
    return occupancy


def format_resource_registry_markdown(fixture: Dict[str, Any], plan: Dict[str, Any]) -> str:
    """List lending-department resources and the scheduled idle beats."""
    occupancy = build_occupancy(plan)
    readers, positions = _resource_index(fixture)
    lines = [
        "### 领卷部门资源登记、共享关系与空闲拍",
        "",
        "| 类型 | 资源 | 物料/属性 | 共享机器 | 计划忙拍 | 空闲拍 | 空闲区间 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    machine_by_reader: Dict[str, set[str]] = {}
    for machine in fixture.get("machines", []):
        for reader_id in machine.get("reader_ids", []):
            machine_by_reader.setdefault(reader_id, set()).add(machine["id"])

    def idle_cell(resource_id: str) -> tuple[int, str]:
        occ = occupancy.get(resource_id)
        if not occ:
            span = plan.get("start_beat", 0)
            end = plan.get("pickup_issued_at_beat", max(
                (op["end"] for op in plan.get("operations", [])), default=span
            ))
            return int(end) - int(span), f"[{span},{end})（本计划未占用）"
        intervals = ", ".join(f"[{i['start']},{i['end']})" for i in occ["idle_intervals"]) or "—"
        return int(occ["idle_beats"]), intervals

    for reader in fixture.get("readers", []):
        idle_beats, idle_text = idle_cell(reader["id"])
        shared_machines = sorted(machine_by_reader.get(reader["id"], set()))
        lines.append(
            f"| 读头 | `{reader['id']}` | 物料 `{reader.get('material_no')}`；"
            f"物理设备 `{reader.get('physical_device_id')}`；容量 {reader.get('capacity', 1)} | "
            f"{', '.join(shared_machines) or '未绑定'} | "
            f"{occupancy.get(reader['id'], {}).get('busy_beats', 0)} | {idle_beats} | {idle_text} |"
        )
    for position in fixture.get("work_positions", []):
        idle_beats, idle_text = idle_cell(position["id"])
        attrs = ["备用"] if position.get("backup") else ["主用"]
        if position.get("protected"):
            attrs.append("受保护")
        lines.append(
            f"| 工作位 | `{position['id']}` | {position.get('label', '')}；{'/'.join(attrs)}；"
            f"容量 {position.get('capacity', 1)} | — | "
            f"{occupancy.get(position['id'], {}).get('busy_beats', 0)} | {idle_beats} | {idle_text} |"
        )
    return "\n".join(lines)


def plan_simple_handover(fixture: Dict[str, Any], request: Dict[str, Any]) -> Dict[str, Any]:
    """Plan the textbook JIA-bibliography / YI-seal handover."""
    request_id = request["id"]
    bundle_id = request.get("bundle_id", "SET-BASE-JIA-YI")
    t0 = int(request.get("start_beat", 0))
    bib_dur = int(request.get("bibliography_duration", 2))
    transfer_dur = int(request.get("transfer_duration", 1))
    seal_dur = int(request.get("seal_duration", 2))
    post_dur = int(request.get("post_duration", 1))
    sig_dur = int(request.get("signature_duration", 1))
    issue_dur = int(request.get("issuance_duration", 1))
    role_earliest = {
        BIBLIOGRAPHY: int(request.get("role_earliest_beat", {}).get(BIBLIOGRAPHY, t0)),
        SEAL: int(request.get("role_earliest_beat", {}).get(SEAL, t0)),
    }

    bundle = get_tool_set(fixture, bundle_id)
    bib_binding = _binding_resources(fixture, bundle, BIBLIOGRAPHY)
    seal_binding = _binding_resources(fixture, bundle, SEAL)

    bib_start = max(t0, role_earliest[BIBLIOGRAPHY])
    bib_end = bib_start + bib_dur
    transfer_start = bib_end
    transfer_end = transfer_start + transfer_dur
    seal_start = max(transfer_end, role_earliest[SEAL])
    seal_end = seal_start + seal_dur
    check_start = seal_end
    check_end = check_start + post_dur
    sig_end = check_end + sig_dur
    pickup_end = sig_end + issue_dur

    volume_ids = request.get("volume_ids", ["VOL-SIMPLE-1"])
    operations = [
        _op(
            f"{request_id}-BIB",
            title="甲台/书目读头验书目",
            phase="work",
            start=bib_start,
            end=bib_end,
            functions=[BIBLIOGRAPHY],
            bundle_id=bundle_id,
            resource_ids=[bib_binding["reader_id"], bib_binding["work_position_id"]],
            machine_ids=[bib_binding["machine_id"]],
            volume_ids=volume_ids,
        ),
        _op(
            f"{request_id}-TRANSFER",
            title="实件连同原归属凭证移交给封签位",
            phase="transfer",
            start=transfer_start,
            end=transfer_end,
            volume_ids=volume_ids,
            note="移交不释放保护；凭证随卷核验",
        ),
        _op(
            f"{request_id}-SEAL",
            title="封签机/封签读头核借件封签",
            phase="work",
            start=seal_start,
            end=seal_end,
            functions=[SEAL],
            bundle_id=bundle_id,
            resource_ids=[seal_binding["reader_id"], seal_binding["work_position_id"]],
            machine_ids=[seal_binding["machine_id"]],
            volume_ids=volume_ids,
        ),
        _op(
            f"{request_id}-CHECK",
            title="交接清单、原归属凭证与许可复核",
            phase="check",
            start=check_start,
            end=check_end,
            volume_ids=volume_ids,
        ),
        _op(
            f"{request_id}-SIGN",
            title="厅方整体交班签名",
            phase="hall_signature",
            start=check_end,
            end=sig_end,
        ),
        _op(
            f"{request_id}-PICKUP",
            title="签名后开具领取单",
            phase="pickup",
            start=sig_end,
            end=pickup_end,
            volume_ids=volume_ids,
        ),
    ]
    if seal_start > transfer_end:
        operations.insert(
            3,
            _op(
                f"{request_id}-WAIT-SEAL",
                title="候真正可接封签设备/时段",
                phase="waiting",
                start=transfer_end,
                end=seal_start,
                note="不使用旧功能单，不使用未起用预置组件",
            ),
        )

    plan = {
        "schema": "museum-handover-plan/v1",
        "request_id": request_id,
        "strategy": "simple_cross_station",
        "selected_method": request.get("selected_method", "simple"),
        "hall_signer": request.get("hall_signer", "厅方值班长"),
        "volume_ids": volume_ids,
        "start_beat": t0,
        "work_end_beat": check_end,
        "hall_signature_interval": [check_end, sig_end],
        "pickup_interval": [sig_end, pickup_end],
        "pickup_issued_at_beat": pickup_end,
        "operations": operations,
        "protection_sessions": [
            _protection_session(
                request_id,
                bundle_id,
                start=t0,
                end=pickup_end,
                resource_ids=[
                    bib_binding["reader_id"],
                    bib_binding["work_position_id"],
                    seal_binding["reader_id"],
                    seal_binding["work_position_id"],
                ],
                phase_intervals=[
                    {"phase": "work", "start": t0, "end": check_end},
                    {"phase": "hall_and_pickup", "start": check_end, "end": pickup_end},
                ],
            )
        ],
        "blocks": [],
    }
    return _finalize_plan(fixture, plan)


def plan_sequential_shared(fixture: Dict[str, Any], request: Dict[str, Any]) -> Dict[str, Any]:
    """Chosen Method B: one protected set; finish old pieces before new shift."""
    request_id = request["id"]
    bundle_id = request.get("bundle_id", "SET-BASE-JIA-YI")
    t0 = int(request.get("start_beat", 0))
    old_duration = int(request.get("old_wrapup_duration", 6))
    new_earliest = int(request.get("new_credential_beat", request.get("new_earliest_beat", 4)))
    bib_duration = int(request.get("new_bibliography_duration", 2))
    seal_duration = int(request.get("new_seal_duration", 3))
    post_duration = int(request.get("post_duration", 1))
    sig_duration = int(request.get("signature_duration", 1))
    issue_duration = int(request.get("issuance_duration", 1))

    old_volume_ids = list(request.get("old_volume_ids", ["VOL-OLD-1", "VOL-OLD-2"]))
    new_volume_ids = list(request.get("new_volume_ids", ["VOL-NEW-1", "VOL-NEW-2"]))
    volume_ids = old_volume_ids + new_volume_ids

    bundle = get_tool_set(fixture, bundle_id)
    bib = _binding_resources(fixture, bundle, BIBLIOGRAPHY)
    seal = _binding_resources(fixture, bundle, SEAL)
    bundle_resources = sorted(
        {
            bib["reader_id"],
            bib["work_position_id"],
            seal["reader_id"],
            seal["work_position_id"],
        }
    )

    old_end = t0 + old_duration
    new_start = max(old_end, new_earliest)
    bib_end = new_start + bib_duration
    seal_end = new_start + seal_duration
    new_role_end = max(bib_end, seal_end)
    check_end = new_role_end + post_duration
    sig_end = check_end + sig_duration
    pickup_end = sig_end + issue_duration

    operations = [
        _op(
            f"{request_id}-OLD-WRAP",
            title="受保护共用套完成尚未签收老卷收尾",
            phase="old_wrapup",
            start=t0,
            end=old_end,
            functions=[BIBLIOGRAPHY, SEAL],
            bundle_id=bundle_id,
            resource_ids=bundle_resources,
            machine_ids=[bib["machine_id"], seal["machine_id"]],
            volume_ids=old_volume_ids,
            note="老件收尾期间整套保护持续有效",
        ),
        _op(
            f"{request_id}-STORE-NEW",
            title="未交新件/新证暂存，保护不撤",
            phase="storage_guard",
            start=old_end,
            end=new_start,
            volume_ids=new_volume_ids,
            note="旧件收尾时长决定新班切换时刻",
        ),
        _op(
            f"{request_id}-NEW-BIB",
            title="新班按甲/书目台实际能力读书目",
            phase="new_work",
            start=new_start,
            end=bib_end,
            functions=[BIBLIOGRAPHY],
            bundle_id=bundle_id,
            resource_ids=[bib["reader_id"], bib["work_position_id"]],
            machine_ids=[bib["machine_id"]],
            volume_ids=new_volume_ids,
        ),
        _op(
            f"{request_id}-NEW-SEAL",
            title="新班按乙/封签台实际能力核封签",
            phase="new_work",
            start=new_start,
            end=seal_end,
            functions=[SEAL],
            bundle_id=bundle_id,
            resource_ids=[seal["reader_id"], seal["work_position_id"]],
            machine_ids=[seal["machine_id"]],
            volume_ids=new_volume_ids,
        ),
        _op(
            f"{request_id}-NEW-CHECK",
            title="新卷身份、封签与原/新凭证复核",
            phase="check",
            start=new_role_end,
            end=check_end,
            volume_ids=volume_ids,
        ),
        _op(
            f"{request_id}-SIGN",
            title="整体交班取得厅方签名",
            phase="hall_signature",
            start=check_end,
            end=sig_end,
        ),
        _op(
            f"{request_id}-PICKUP",
            title="签名后为合格卷开具领取单",
            phase="pickup",
            start=sig_end,
            end=pickup_end,
            volume_ids=volume_ids,
        ),
    ]

    plan = {
        "schema": "museum-handover-plan/v1",
        "request_id": request_id,
        "strategy": "sequential_protected_shared",
        "selected_method": "B",
        "choice_reason": request.get(
            "choice_reason",
            "东馆降回旧版后只锁定一套已证实互补用具；串行切班在一套工具和充分等候窗口内可完成，且保护连续。",
        ),
        "hall_signer": request.get("hall_signer", "厅方值班长-秦"),
        "volume_ids": volume_ids,
        "old_volume_ids": old_volume_ids,
        "new_volume_ids": new_volume_ids,
        "start_beat": t0,
        "old_wrapup_end_beat": old_end,
        "new_shift_start_beat": new_start,
        "work_end_beat": check_end,
        "hall_signature_interval": [check_end, sig_end],
        "pickup_interval": [sig_end, pickup_end],
        "pickup_issued_at_beat": pickup_end,
        "operations": operations,
        "protection_sessions": [
            _protection_session(
                request_id,
                bundle_id,
                start=t0,
                end=pickup_end,
                resource_ids=bundle_resources,
                phase_intervals=[
                    {"phase": "old_wrapup", "start": t0, "end": old_end},
                    {"phase": "new_pieces_storage_guard", "start": old_end, "end": new_start},
                    {"phase": "new_shift_and_pickup", "start": new_start, "end": pickup_end},
                ],
            )
        ],
        "blocks": [],
    }
    return _finalize_plan(fixture, plan)


def plan_parallel_two_sets(fixture: Dict[str, Any], request: Dict[str, Any]) -> Dict[str, Any]:
    """Method A reference: lock two disjoint complete sets and run phases in parallel."""
    request_id = request["id"]
    old_bundle_id = request.get("old_bundle_id", "SET-GUI")
    new_bundle_id = request.get("new_bundle_id", "SET-DING")
    t0 = int(request.get("start_beat", 0))
    old_duration = int(request.get("old_wrapup_duration", 6))
    new_earliest = int(request.get("new_credential_beat", 0))
    bib_duration = int(request.get("new_bibliography_duration", 2))
    seal_duration = int(request.get("new_seal_duration", 3))
    post_duration = int(request.get("post_duration", 1))
    sig_duration = int(request.get("signature_duration", 1))
    issue_duration = int(request.get("issuance_duration", 1))

    old_volume_ids = list(request.get("old_volume_ids", ["VOL-OLD-1", "VOL-OLD-2"]))
    new_volume_ids = list(request.get("new_volume_ids", ["VOL-NEW-1", "VOL-NEW-2"]))
    volume_ids = old_volume_ids + new_volume_ids

    missing = [b for b in (old_bundle_id, new_bundle_id) if not any(
        s.get("id") == b for s in fixture.get("tool_sets", [])
    )]
    if missing:
        return {
            "schema": "museum-handover-plan/v1",
            "request_id": request_id,
            "strategy": "parallel_two_sets",
            "selected_method": "A",
            "status": "waiting_resources",
            "validation_errors": [f"并行法缺少完整工具套: {', '.join(missing)}；工作位/工具不足须候办"],
            "blocks": [{"type": "missing_tool_set", "bundle_ids": missing}],
            "operations": [],
            "protection_sessions": [],
            "occupancy": {},
            "timeline": [],
        }

    old_bundle = get_tool_set(fixture, old_bundle_id)
    new_bundle = get_tool_set(fixture, new_bundle_id)
    old_bib = _binding_resources(fixture, old_bundle, BIBLIOGRAPHY)
    old_seal = _binding_resources(fixture, old_bundle, SEAL)
    new_bib = _binding_resources(fixture, new_bundle, BIBLIOGRAPHY)
    new_seal = _binding_resources(fixture, new_bundle, SEAL)

    old_resources = {
        old_bib["reader_id"], old_bib["work_position_id"],
        old_seal["reader_id"], old_seal["work_position_id"],
    }
    new_resources = {
        new_bib["reader_id"], new_bib["work_position_id"],
        new_seal["reader_id"], new_seal["work_position_id"],
    }
    overlap = old_resources & new_resources
    if overlap:
        return {
            "schema": "museum-handover-plan/v1",
            "request_id": request_id,
            "strategy": "parallel_two_sets",
            "selected_method": "A",
            "status": "blocked",
            "validation_errors": [f"两套工具存在共享资源 {sorted(overlap)}，不能同时占两套"],
            "blocks": [{"type": "resource_overlap", "resources": sorted(overlap)}],
            "operations": [],
            "protection_sessions": [],
            "occupancy": {},
            "timeline": [],
        }

    old_end = t0 + old_duration
    new_start = max(t0, new_earliest)
    # The second set's two checks share one registered work position in the
    # fixture, so they are sequenced there; the two *phases/sets* still run in
    # parallel across disjoint physical resources.
    new_bib_start = new_start
    new_bib_end = new_bib_start + bib_duration
    new_seal_start = new_bib_end
    new_seal_end = new_seal_start + seal_duration
    new_phase_end = new_seal_end + post_duration
    work_end = max(old_end, new_phase_end)
    sig_end = work_end + sig_duration
    pickup_end = sig_end + issue_duration

    old_resource_list = sorted(old_resources)
    new_resource_list = sorted(new_resources)
    operations = [
        _op(
            f"{request_id}-OLD-PARALLEL",
            title="第一套：老件独立收尾",
            phase="old_parallel",
            start=t0,
            end=old_end,
            functions=[BIBLIOGRAPHY, SEAL],
            bundle_id=old_bundle_id,
            resource_ids=old_resource_list,
            machine_ids=[old_bib["machine_id"], old_seal["machine_id"]],
            volume_ids=old_volume_ids,
        ),
        _op(
            f"{request_id}-NEW-BIB-PARALLEL",
            title="第二套：新卷读书目",
            phase="new_parallel",
            start=new_start,
            end=new_bib_end,
            functions=[BIBLIOGRAPHY],
            bundle_id=new_bundle_id,
            resource_ids=[new_bib["reader_id"], new_bib["work_position_id"]],
            machine_ids=[new_bib["machine_id"]],
            volume_ids=new_volume_ids,
        ),
        _op(
            f"{request_id}-NEW-SEAL-PARALLEL",
            title="第二套：新卷核封签（同一工作位接续书目）",
            phase="new_parallel",
            start=new_seal_start,
            end=new_seal_end,
            functions=[SEAL],
            bundle_id=new_bundle_id,
            resource_ids=[new_seal["reader_id"], new_seal["work_position_id"]],
            machine_ids=[new_seal["machine_id"]],
            volume_ids=new_volume_ids,
        ),
        _op(
            f"{request_id}-NEW-CHECK-PARALLEL",
            title="第二套新卷复核",
            phase="check",
            start=new_seal_end,
            end=new_phase_end,
            volume_ids=new_volume_ids,
        ),
        _op(
            f"{request_id}-SIGN",
            title="两阶段并行完成后厅方签名",
            phase="hall_signature",
            start=work_end,
            end=sig_end,
        ),
        _op(
            f"{request_id}-PICKUP",
            title="签名后开具领取单",
            phase="pickup",
            start=sig_end,
            end=pickup_end,
            volume_ids=volume_ids,
        ),
    ]
    plan = {
        "schema": "museum-handover-plan/v1",
        "request_id": request_id,
        "strategy": "parallel_two_sets",
        "selected_method": "A",
        "choice_reason": "两套物理不相交工具和工作位齐备，两阶段短时并行。",
        "hall_signer": request.get("hall_signer", "厅方值班长-秦"),
        "volume_ids": volume_ids,
        "old_volume_ids": old_volume_ids,
        "new_volume_ids": new_volume_ids,
        "start_beat": t0,
        "parallel_overlap_interval": [t0, min(old_end, new_phase_end)],
        "work_end_beat": work_end,
        "hall_signature_interval": [work_end, sig_end],
        "pickup_interval": [sig_end, pickup_end],
        "pickup_issued_at_beat": pickup_end,
        "operations": operations,
        "protection_sessions": [
            _protection_session(
                request_id,
                old_bundle_id,
                start=t0,
                end=pickup_end,
                resource_ids=old_resource_list,
                phase_intervals=[{"phase": "old_parallel", "start": t0, "end": old_end}],
            ),
            _protection_session(
                request_id,
                new_bundle_id,
                start=t0,
                end=pickup_end,
                resource_ids=new_resource_list,
                phase_intervals=[{"phase": "new_parallel", "start": new_start, "end": new_phase_end}],
            ),
        ],
        "blocks": [],
    }
    return _finalize_plan(fixture, plan)


def plan_ab_simultaneous_conflict(fixture: Dict[str, Any], *, at_beat: int = 6) -> Dict[str, Any]:
    """The negative case: same material/shared head and mandatory simultaneous work."""
    request_id = "REQ-AB-SAME-MATERIAL-SIMULTANEOUS"
    bundle_id = "SET-AB-SAME-MATERIAL-CONFLICT"
    start = int(at_beat)
    duration = 2
    end = start + duration
    bundle = get_tool_set(fixture, bundle_id)
    bib = _binding_resources(fixture, bundle, BIBLIOGRAPHY)
    seal = _binding_resources(fixture, bundle, SEAL)
    plan: Dict[str, Any] = {
        "schema": "museum-handover-plan/v1",
        "request_id": request_id,
        "strategy": "simultaneous_shared_material_conflict",
        "selected_method": "none",
        "hall_signer": "厅方值班长-秦",
        "volume_ids": ["VOL-SIMPLE-1"],
        "start_beat": start,
        "require_simultaneous": True,
        "simultaneous_functions": [BIBLIOGRAPHY, SEAL],
        "operations": [
            _op(
                f"{request_id}-BIB",
                title="甲台必须同时读书目",
                phase="simultaneous",
                start=start,
                end=end,
                functions=[BIBLIOGRAPHY],
                bundle_id=bundle_id,
                resource_ids=[bib["reader_id"], bib["work_position_id"]],
                machine_ids=[bib["machine_id"]],
                volume_ids=["VOL-SIMPLE-1"],
            ),
            _op(
                f"{request_id}-SEAL",
                title="乙台必须同时核封签",
                phase="simultaneous",
                start=start,
                end=end,
                functions=[SEAL],
                bundle_id=bundle_id,
                resource_ids=[seal["reader_id"], seal["work_position_id"]],
                machine_ids=[seal["machine_id"]],
                volume_ids=["VOL-SIMPLE-1"],
            ),
        ],
        "protection_sessions": [],
        "blocks": [],
    }
    return _finalize_plan(fixture, plan)


# ---------------------------------------------------------------------------
# Durable execution, custody, signature and pickup
# ---------------------------------------------------------------------------


def register_plan_request(
    store: HandoverStore,
    state: Dict[str, Any],
    plan: Dict[str, Any],
    *,
    persist_protection: bool = True,
) -> Dict[str, Any]:
    request_id = plan["request_id"]
    request = {
        "id": request_id,
        "strategy": plan.get("strategy"),
        "selected_method": plan.get("selected_method"),
        "status": plan.get("status", "scheduled"),
        "plan_digest": fixture_digest(plan),
        "volume_ids": plan.get("volume_ids", []),
        "pickup_issued_at_beat": plan.get("pickup_issued_at_beat"),
        "hall_signer": plan.get("hall_signer"),
        "validation_errors": plan.get("validation_errors", []),
    }
    state["requests"][request_id] = request

    if plan.get("status") != "scheduled":
        add_event(
            store,
            state,
            "handover_blocked",
            f"交接请求 {request_id} 不能排程：{'；'.join(plan.get('validation_errors', []))}",
            beat=int(plan.get("start_beat", state["clock"]["beat"])),
            request_id=request_id,
            errors=plan.get("validation_errors", []),
        )
        store.save(state)
        return request

    # Persist every protection lock before any work operation is recorded.
    for session in plan.get("protection_sessions", []):
        session = copy.deepcopy(session)
        event = add_event(
            store,
            state,
            "protection_locked",
            f"已先保存有效保护 {session['id']}（{session['tool_set_id']}，"
            f"[{session['start_beat']},{session['end_beat']})）",
            beat=int(session["start_beat"]),
            request_id=request_id,
            protection_session_id=session["id"],
            tool_set_id=session["tool_set_id"],
            resource_ids=session["resource_ids"],
            phase_intervals=session["phase_intervals"],
        )
        session["lock_persisted"] = True
        session["lock_event_seq"] = event["seq"]
        state["protection_sessions"].append(session)
        store.save(state)

    for op in plan.get("operations", []):
        if op["phase"] in {"hall_signature", "pickup"}:
            continue
        allocation = {
            "request_id": request_id,
            "operation_id": op["id"],
            "title": op["title"],
            "phase": op["phase"],
            "start_beat": op["start"],
            "end_beat": op["end"],
            "resource_ids": op["resource_ids"],
            "machine_ids": op["machine_ids"],
            "volume_ids": op["volume_ids"],
        }
        state["allocations"].append(allocation)
        add_event(
            store,
            state,
            "handover_operation",
            f"{op['title']}：[{op['start']},{op['end']})",
            beat=int(op["start"]),
            **allocation,
        )
    request["status"] = "work_completed"
    add_event(
        store,
        state,
        "handover_work_completed",
        f"交接请求 {request_id} 的两阶段/逐台实卷办理已完成，等待厅方签名。",
        beat=int(plan.get("work_end_beat", max(o["end"] for o in plan["operations"]))),
        request_id=request_id,
    )
    store.save(state)
    return request


def record_custody(
    store: HandoverStore,
    state: Dict[str, Any],
    volume_id: str,
    *,
    to_holder: str,
    beat: int,
    action: str,
    from_holder: Optional[str] = None,
    credential_id: Optional[str] = None,
    note: str = "",
) -> Dict[str, Any]:
    volume = state["volumes"].get(volume_id)
    if volume is None:
        raise StateError(f"台账中没有卷: {volume_id}")
    previous = from_holder or volume.get("holder")
    record = {
        "beat": int(beat),
        "volume_id": volume_id,
        "from_holder": previous,
        "to_holder": to_holder,
        "action": action,
        "credential_id": credential_id or volume.get("credential_id"),
        "note": note,
    }
    state.setdefault("custody_records", []).append(record)
    volume["holder"] = to_holder
    volume.setdefault("custody_history", []).append(record)
    event = add_event(
        store,
        state,
        "custody_transfer",
        f"{volume_id} {action}: {previous} → {to_holder}",
        **record,
    )
    record["event_seq"] = event["seq"]
    store.save(state)
    return record


def custody_at(state: Dict[str, Any], beat: int, volume_id: Optional[str] = None) -> Dict[str, Any]:
    """Reconstruct who held each volume at a historical beat after reopening."""
    result: Dict[str, Any] = {}
    volume_ids = [volume_id] if volume_id else sorted(state.get("volumes", {}))
    for vid in volume_ids:
        volume = state["volumes"][vid]
        holder = volume.get("initial_holder")
        active_record = None
        for record in state.get("custody_records", []):
            if record.get("volume_id") != vid:
                continue
            if int(record["beat"]) <= int(beat):
                holder = record["to_holder"]
                active_record = record
            else:
                break
        result[vid] = {
            "volume_id": vid,
            "title": volume.get("title"),
            "kind": volume.get("kind"),
            "holder_at_beat": holder,
            "last_transfer": active_record,
            "credential_id": volume.get("credential_id"),
            "identity_permitted": volume.get("identity_permitted"),
            "seal_permitted": volume.get("seal_permitted"),
            "pickup_order_id": volume.get("pickup_order_id"),
        }
    return result


def custody_trace_markdown(state: Dict[str, Any]) -> str:
    lines = ["## 重开台账后的持卷追踪", "", "| 拍 | 卷 | 动作 | 交出方 → 持有方 | 凭证 |", "| --- | --- | --- | --- | --- |"]
    for record in state.get("custody_records", []):
        lines.append(
            f"| {record['beat']} | `{record['volume_id']}` | {record['action']} | "
            f"{record['from_holder']} → **{record['to_holder']}** | `{record.get('credential_id')}` |"
        )
    lines.extend(["", "### 关键拍点的当时持有人", ""])
    for beat in sorted({0, 4, 6, 9, 12} | {int(r["beat"]) for r in state.get("custody_records", [])}):
        snapshot = custody_at(state, beat)
        bits = [f"{vid}={item['holder_at_beat']}" for vid, item in snapshot.items()]
        lines.append(f"- 第 {beat} 拍：" + "；".join(bits))
    return "\n".join(lines)


def sign_hall(
    store: HandoverStore,
    state: Dict[str, Any],
    request_id: str,
    *,
    signer: str = "厅方值班长",
    beat: Optional[int] = None,
) -> Dict[str, Any]:
    request = state["requests"].get(request_id)
    if request is None:
        raise StateError(f"未知交接请求: {request_id}")
    if request.get("status") not in {"work_completed", "hall_signed"}:
        raise StateError(f"请求 {request_id} 尚未完成办理，不能取得厅方签名")
    existing = state.get("signatures", {}).get(request_id)
    if existing:
        return existing

    beat = int(state["clock"]["beat"] if beat is None else beat)
    volume_snapshot = {
        vid: custody_at(state, beat, vid)[vid]
        for vid in request.get("volume_ids", [])
        if vid in state.get("volumes", {})
    }
    payload = {
        "schema": "museum-hall-signature/v1",
        "request_id": request_id,
        "plan_digest": request.get("plan_digest"),
        "signer": signer,
        "beat": beat,
        "volume_ids": request.get("volume_ids", []),
        "volume_custody": volume_snapshot,
        "protection_session_ids": [
            s["id"] for s in state.get("protection_sessions", []) if s.get("request_id") == request_id
        ],
    }
    signature = sign_payload(state["hall_signing_secret"], payload)
    record = {
        "id": f"SIG-{request_id}",
        "request_id": request_id,
        "signer": signer,
        "beat": beat,
        "payload": payload,
        "signature": signature,
        "verified": True,
    }
    state["signatures"][request_id] = record
    request["hall_signature_id"] = record["id"]
    request["status"] = "hall_signed"
    add_event(
        store,
        state,
        "hall_signed",
        f"厅方 {signer} 已对整体交班签名 {record['id']}；此后才可开领取单。",
        beat=beat,
        request_id=request_id,
        signature_id=record["id"],
        signature=signature,
    )
    store.save(state)
    return record


def verify_hall_signature(state: Dict[str, Any], request_id: str) -> bool:
    record = state.get("signatures", {}).get(request_id)
    if not record:
        return False
    payload = dict(record["payload"])
    payload["signature"] = record.get("signature")
    return verify_signature(state["hall_signing_secret"], payload)


def issue_pickup_orders(
    store: HandoverStore,
    state: Dict[str, Any],
    request_id: str,
    *,
    beat: Optional[int] = None,
) -> List[Dict[str, Any]]:
    if not verify_hall_signature(state, request_id):
        raise StateError(f"请求 {request_id} 没有有效的厅方签名，禁止开具领取单")
    request = state["requests"][request_id]
    beat = int(state["clock"]["beat"] if beat is None else beat)
    orders: List[Dict[str, Any]] = []
    for volume_id in request.get("volume_ids", []):
        volume = state["volumes"].get(volume_id)
        if volume is None:
            continue
        if volume.get("pickup_order_id"):
            orders.append(state["pickup_orders"][volume["pickup_order_id"]])
            continue
        credential = state.get("credentials", {}).get(volume.get("credential_id", ""))
        has_verified_credential = credential is None or credential.get("verified") is True
        has_original_ownership = (
            volume.get("kind") != "old"
            or (credential is not None and credential.get("type") == "original_ownership")
        )
        eligible = (
            volume.get("physically_received") is True
            and volume.get("identity_permitted") is True
            and volume.get("seal_permitted") is True
            and has_verified_credential
            and has_original_ownership
        )
        if not eligible:
            add_event(
                store,
                state,
                "pickup_withheld",
                f"卷 {volume_id} 未真正递入或身份/封签/凭证不许可，不开领取单。",
                beat=beat,
                request_id=request_id,
                volume_id=volume_id,
            )
            continue
        order_id = f"PO-{request_id}-{volume_id}"
        order = {
            "id": order_id,
            "request_id": request_id,
            "volume_id": volume_id,
            "title": volume.get("title"),
            "credential_id": volume.get("credential_id"),
            "hall_signature_id": request.get("hall_signature_id"),
            "issued_beat": beat,
            "issued_by": "领卷部门-领取单台",
            "status": "issued",
        }
        state["pickup_orders"][order_id] = order
        volume["pickup_order_id"] = order_id
        add_event(
            store,
            state,
            "pickup_issued",
            f"厅方签名后为合格卷 {volume_id} 开具领取单 {order_id}。",
            beat=beat,
            **order,
        )
        orders.append(order)
    request["status"] = "pickup_issued" if orders else request.get("status")
    store.save(state)
    return orders


def verify_protection_continuity(state: Dict[str, Any], request_id: str) -> Dict[str, Any]:
    """Check persisted, contiguous protection coverage for one handover request."""
    request = state["requests"].get(request_id)
    if request is None:
        raise StateError(f"未知交接请求: {request_id}")
    sessions = [
        s for s in state.get("protection_sessions", []) if s.get("request_id") == request_id
    ]
    if not sessions:
        if request.get("status") == "blocked":
            return {"ok": True, "gaps": [], "note": "请求被阻止，未开始受保护作业"}
        raise StateError(f"请求 {request_id} 没有任何已保存保护会话")

    start = min(int(s["start_beat"]) for s in sessions)
    end = max(int(s["end_beat"]) for s in sessions)
    intervals = [{"start": s["start_beat"], "end": s["end_beat"]} for s in sessions]
    merged = merge_intervals(intervals)
    gaps: List[Dict[str, int]] = []
    cursor = start
    for interval in merged:
        if interval["start"] > cursor:
            gaps.append({"start": cursor, "end": interval["start"]})
        cursor = max(cursor, interval["end"])
    if cursor < end:
        gaps.append({"start": cursor, "end": end})

    event_seqs = {e["seq"]: e for e in state.get("events", [])}
    for session in sessions:
        if not session.get("lock_persisted"):
            gaps.append({"start": session["start_beat"], "end": session["end_beat"], "reason": "lock_not_persisted"})
        seq = session.get("lock_event_seq")
        event = event_seqs.get(seq) if isinstance(seq, int) else None
        if event is None or event.get("kind") != "protection_locked":
            gaps.append({"start": session["start_beat"], "end": session["end_beat"], "reason": "lock_event_missing"})

    # Every recorded allocation must lie inside at least one session interval.
    for allocation in state.get("allocations", []):
        if allocation.get("request_id") != request_id:
            continue
        covered = any(
            int(s["start_beat"]) <= int(allocation["start_beat"])
            and int(allocation["end_beat"]) <= int(s["end_beat"])
            for s in sessions
        )
        if not covered:
            gaps.append(
                {
                    "start": int(allocation["start_beat"]),
                    "end": int(allocation["end_beat"]),
                    "reason": f"operation {allocation.get('operation_id')} outside protection",
                }
            )
    return {"ok": not gaps, "gaps": gaps, "covered_start": start, "covered_end": end, "sessions": len(sessions)}


# ---------------------------------------------------------------------------
# Scenario mutations used by the pilot/replay
# ---------------------------------------------------------------------------


def with_yi_rollback(fixture: Dict[str, Any], *, at_beat: int = 2) -> Dict[str, Any]:
    """Return a fixture copy where YI genuinely rolls back and loses seal."""
    mutated = copy.deepcopy(fixture)
    yi = next(m for m in mutated["machines"] if m["id"] == "YI")
    yi["current_version"] = "reader-service-v5.9-rollback"
    yi["runtime_state"] = "rolled_back"
    yi["lost_functions"] = [SEAL]
    yi["boot_receipt"] = {
        "receipt_id": "R-YI-ROLLBACK-0003",
        "slot": "a",
        "generation": 5,
        "result": "pass",
        "observed_beat": at_beat,
        "note": "乙台真实回退旧版后的恢复开机回执；旧版没有封签能力",
    }
    yi["read_summaries"].append(
        {
            "id": "SUM-YI-SEAL-ROLLBACK",
            "observed_beat": at_beat,
            "source_receipt_id": "R-YI-ROLLBACK-0003",
            "findings": {
                BIBLIOGRAPHY: {"result": "not-proven", "detail": "回退版未配置书目读件"},
                SEAL: {
                    "result": "absent",
                    "probe": "loan-seal-reader",
                    "detail": "封签核证模块在旧版中不存在",
                },
            },
        }
    )
    yi["current_summary_id"] = "SUM-YI-SEAL-ROLLBACK"
    return mutated


def with_yi_restored_shared_material(fixture: Dict[str, Any], *, at_beat: int = 6) -> Dict[str, Any]:
    """Restore YI capability but register JIA/YI on one same-material shared head."""
    mutated = copy.deepcopy(fixture)
    yi = next(m for m in mutated["machines"] if m["id"] == "YI")
    yi["current_version"] = "reader-service-v6.2-restored"
    yi["runtime_state"] = "active"
    yi["lost_functions"] = []
    yi["boot_receipt"] = {
        "receipt_id": "R-YI-RESTORED-0006",
        "slot": "b",
        "generation": 6,
        "result": "pass",
        "observed_beat": at_beat,
        "note": "乙台重新在岗后的真实启动回执",
    }
    yi["read_summaries"].append(
        {
            "id": "SUM-YI-SEAL-RESTORED",
            "observed_beat": at_beat,
            "source_receipt_id": "R-YI-RESTORED-0006",
            "findings": {
                SEAL: {"result": "pass", "probe": "loan-seal-reader", "detail": "乙台恢复封签能力"}
            },
        }
    )
    yi["current_summary_id"] = "SUM-YI-SEAL-RESTORED"
    # The negative registration is introduced by the lending department's
    # inventory edit: both stations are put on one same-material shared head.
    mutated["readers"].append(
        {
            "id": "RD-AB-SHARED",
            "material_no": "MAT-READ-AB-SAME",
            "function": "both",
            "physical_device_id": "DEV-AB-SHARED-ONE-HEAD",
            "capacity": 1,
            "note": "反例登记：甲乙两台被编成同一物料号并共用一支物理读头；核算时只能算一台验卷设备",
        }
    )
    mutated.setdefault("device_shares", []).append(
        {
            "physical_device_id": "DEV-AB-SHARED-ONE-HEAD",
            "reader_ids": ["RD-AB-SHARED"],
            "machine_ids": ["JIA", "YI"],
            "shared": True,
            "note": "两个台共享一支读头；不得按两台机器计作两套用具",
        }
    )
    mutated["tool_sets"].append(
        {
            "id": "SET-AB-SAME-MATERIAL-CONFLICT",
            "name": "甲乙同物料号共用读头反例套",
            "description": "甲乙读头被编成同一物料号且实际共用一支容量为 1 的读头；若书目与封签必须同时做，则无法排程。",
            "role_bindings": {
                BIBLIOGRAPHY: {
                    "machine_id": "JIA",
                    "reader_id": "RD-AB-SHARED",
                    "work_position_id": "WP-JIA",
                },
                SEAL: {
                    "machine_id": "YI",
                    "reader_id": "RD-AB-SHARED",
                    "work_position_id": "WP-YI",
                },
            },
        }
    )
    # The negative registration intentionally points both stations at one head.
    for machine_id in ("JIA", "YI"):
        machine = next(m for m in mutated["machines"] if m["id"] == machine_id)
        machine["reader_ids"] = ["RD-AB-SHARED"]
    return mutated


# ---------------------------------------------------------------------------
# Small CLI for inspection and reopening traces
# ---------------------------------------------------------------------------


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser():
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m museum_update.handover",
        description="东馆馆际隔离交接试办：能力矩阵、排程、签名领取和重开追踪",
    )
    parser.add_argument("--state-dir", default=None, help="交接台账目录")
    sub = parser.add_subparsers(dest="command", required=True)

    p_matrix = sub.add_parser("matrix", help="从实机摘要和生效审批生成逐台能力表")
    p_matrix.add_argument("--fixture", required=True)
    p_matrix.add_argument("--at-beat", type=int, default=0)
    p_matrix.add_argument("--json", action="store_true")
    p_matrix.set_defaults(func=cmd_matrix)

    p_trace = sub.add_parser("trace", help="重开持久台账，追出各拍谁持有哪件")
    p_trace.add_argument("--volume", default=None)
    p_trace.add_argument("--at-beat", type=int, default=None)
    p_trace.add_argument("--json", action="store_true")
    p_trace.set_defaults(func=cmd_trace)

    p_verify = sub.add_parser("verify", help="校验保护连续性、厅方签名和领取单")
    p_verify.add_argument("request_id")
    p_verify.set_defaults(func=cmd_verify)
    return parser


def cmd_matrix(args) -> int:
    fixture = load_fixture(args.fixture)
    matrix = capability_matrix(fixture, args.at_beat)
    if args.json:
        _print_json(matrix)
    else:
        print(format_matrix_markdown(matrix))
    return 0


def _store_from_args(args) -> HandoverStore:
    return HandoverStore(args.state_dir or DEFAULT_STATE_DIR)


def cmd_trace(args) -> int:
    state = _store_from_args(args).load()
    if args.json:
        _print_json(custody_at(state, args.at_beat if args.at_beat is not None else 999999, args.volume))
    else:
        print(custody_trace_markdown(state))
    return 0


def cmd_verify(args) -> int:
    state = _store_from_args(args).load()
    continuity = verify_protection_continuity(state, args.request_id)
    signature_ok = verify_hall_signature(state, args.request_id)
    result = {
        "request_id": args.request_id,
        "protection_continuity": continuity,
        "hall_signature_valid": signature_ok,
        "pickup_orders": list(
            o for o in state.get("pickup_orders", {}).values() if o.get("request_id") == args.request_id
        ),
    }
    _print_json(result)
    return 0 if continuity["ok"] and signature_ok else 3


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except (StateError, FileNotFoundError) as exc:
        print(f"错误: {exc}", flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
