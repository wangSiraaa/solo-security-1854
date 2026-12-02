#!/usr/bin/env python3
"""Run the East Hall inter-museum handover pilot and write its Markdown record.

The runner exercises:

1. the evidence-bound per-machine capability matrix;
2. the textbook JIA-bibliography / YI-seal valid handover;
3. YI's genuine rollback and waiting for a real seal-capable device;
4. the same-material/shared-read-head simultaneous conflict;
5. the chosen Method B sequential protected cutover in two resource profiles;
6. a reopenable custody replay with unsigned old volumes and newly arrived proof.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from museum_update import handover as h  # noqa: E402

FIXTURE_PATH = ROOT / "inputs" / "handover-east-hall.json"
STATE_ROOT = ROOT / "state" / "handover-pilot"
RECORD_PATH = ROOT / "records" / "handover-pilot.md"


class Report:
    def __init__(self) -> None:
        self.parts: List[str] = []
        self.checks: List[tuple[str, bool, str]] = []

    def add(self, text: str = "") -> None:
        self.parts.append(text)

    def check(self, description: str, ok: bool, detail: str = "") -> None:
        if not ok:
            raise AssertionError(f"{description}: {detail}")
        self.checks.append((description, True, detail))

    def code(self, value: Any, language: str = "json") -> None:
        if isinstance(value, str):
            text = value
        else:
            text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
        self.add(f"```{language}\n{text.rstrip()}\n```")

    def command(self, args: Sequence[str], cwd: Path = ROOT) -> str:
        cmd = [sys.executable, "-m", "museum_update.handover", *args]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        proc = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True)
        shown = "python3 -m museum_update.handover " + " ".join(str(a) for a in args)
        output = proc.stdout
        if proc.stderr:
            output += ("\n" if output and not output.endswith("\n") else "") + proc.stderr
        self.add(f"`$ {shown}`\n\n```text\n{output.rstrip()}\n```")
        if proc.returncode != 0:
            raise AssertionError(f"command failed {proc.returncode}: {shown}\n{output}")
        return proc.stdout

    def write(self) -> None:
        checks = ["## 自动核对点", ""]
        for description, _, detail in self.checks:
            suffix = f"（{detail}）" if detail else ""
            checks.append(f"- ✅ {description}{suffix}")
        self.parts.insert(1, "\n".join(checks) + "\n")
        RECORD_PATH.parent.mkdir(parents=True, exist_ok=True)
        RECORD_PATH.write_text("\n\n".join(self.parts) + "\n", encoding="utf-8")


def timeline_table(plan: Dict[str, Any]) -> str:
    lines = [
        "| 操作 | 阶段 | 区间（拍） | 资源 |",
        "| --- | --- | --- | --- |",
    ]
    for op in plan["operations"]:
        resources = ", ".join(f"`{r}`" for r in op.get("resource_ids", [])) or "—"
        lines.append(
            f"| {op['id']} | {op['phase']} | [{op['start']},{op['end']}) | {resources} |"
        )
    return "\n".join(lines)


def occupancy_table(plan: Dict[str, Any]) -> str:
    lines = ["| 资源 | 实际忙区间 | 合计忙拍 | 计划内空闲拍 |", "| --- | --- | --- | --- |"]
    for resource_id, occ in sorted(plan.get("occupancy", {}).items()):
        intervals = ", ".join(f"[{i['start']},{i['end']})" for i in occ["merged_busy_intervals"])
        lines.append(
            f"| `{resource_id}` | {intervals} | {occ['busy_beats']} | {occ.get('idle_beats', 0)} |"
        )
    return "\n".join(lines)


def execute_b_case(
    report: Report,
    *,
    dirname: str,
    title: str,
    fixture: Dict[str, Any],
    request: Dict[str, Any],
    moves: Sequence[tuple[str, str, int, str]],
    credential_events: Sequence[tuple[int, str, str]] = (),
) -> Dict[str, Any]:
    state_dir = STATE_ROOT / dirname
    import shutil

    shutil.rmtree(state_dir, ignore_errors=True)
    store = h.HandoverStore(state_dir)
    state = h.initialize_ledger(store, fixture, force=True)
    plan = h.plan_sequential_shared(fixture, request)
    report.check(f"{title}：Method B 排程成功", plan["status"] == "scheduled", ";".join(plan["validation_errors"]))
    h.register_plan_request(store, state, plan)

    for beat, kind, message in credential_events:
        h.add_event(store, state, kind, message, beat=beat)

    for volume_id, holder, beat, action in moves:
        h.record_custody(store, state, volume_id, to_holder=holder, beat=beat, action=action)

    sign_beat = int(plan["hall_signature_interval"][1])
    issue_beat = int(plan["pickup_issued_at_beat"])
    signature = h.sign_hall(
        store, state, request["id"], signer=request.get("hall_signer", "厅方值班长-秦"), beat=sign_beat
    )
    orders = h.issue_pickup_orders(store, state, request["id"], beat=issue_beat)
    for volume_id in request.get("volume_ids", []):
        h.record_custody(
            store,
            state,
            volume_id,
            to_holder="PICKUP-DESK",
            beat=issue_beat,
            action="领取单已签发，实卷交领取部门",
        )

    reopened = h.HandoverStore(state_dir).load()
    continuity = h.verify_protection_continuity(reopened, request["id"])
    signature_ok = h.verify_hall_signature(reopened, request["id"])
    report.check(f"{title}：重开后厅方签名仍有效", signature_ok)
    report.check(f"{title}：保护区间连续无缺口", continuity["ok"], json.dumps(continuity.get("gaps", []), ensure_ascii=False))
    report.check(f"{title}：四张/全部合格卷均有领取单", len(orders) == len(request.get("volume_ids", [])), f"orders={len(orders)}")

    return {
        "state_dir": state_dir,
        "store": store,
        "state": state,
        "reopened": reopened,
        "plan": plan,
        "signature": signature,
        "orders": orders,
        "continuity": continuity,
    }


def main() -> int:
    report = Report()
    base = h.load_fixture(FIXTURE_PATH)
    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    import shutil

    shutil.rmtree(STATE_ROOT, ignore_errors=True)
    STATE_ROOT.mkdir(parents=True, exist_ok=True)

    report.add("# 东馆读件台降回旧版：馆际隔离柜交接试办记录")
    report.add(
        "本记录由 `scripts/run_handover_pilot.py` 实际调用 `museum_update.handover` "
        "生成。时间使用确定性的维护拍（1 拍可解释为 1 分钟），区间为半开区间 "
        "`[start,end)`；所有台账写入 `state/handover-pilot/`，重开进程后可按事件和持卷记录追出当时持有人。"
    )
    report.add(
        "## 策略选择\n\n"
        "**本次验收选择 Method B：在受保护共用/互补工具套上先完成老件，再连续切到新班。** "
        "东馆乙台已真实回退、现场可能只有一套经真机证齐备的 `SET-BASE-JIA-YI`；Method B "
        "只占一套工具，旧件收尾期间保护会话不结束，切班时以同一会话的阶段区间续接，因此不会出现"
        "“从未保存任何有效保护”的间隙。Method A（两套物理不相交工具短时并行）也已实现并由单元测试覆盖，"
        "文末给出同工作量对照，但不作为本次验收路径。"
    )

    # 1. Evidence-bound matrix.
    report.add("## 1. 维护端能力核算：实机摘要 × 生效审批 × 物理端口")
    matrix0 = h.capability_matrix(base, 0)
    report.add(h.format_matrix_markdown(matrix0))
    report.add("\n实际 CLI 输出：")
    report.command(["matrix", "--fixture", str(FIXTURE_PATH.relative_to(ROOT)), "--at-beat", "0"])
    report.check("甲台仅验书目有完整真机证和生效审批", {
        m["machine_id"]: m for m in matrix0["machines"]
    }["JIA"]["capabilities"][h.BIBLIOGRAPHY]["allowed"])
    report.check("乙台仅核封签有完整真机证和生效审批", {
        m["machine_id"]: m for m in matrix0["machines"]
    }["YI"]["capabilities"][h.SEAL]["allowed"])
    report.check("甲台封签不能凭未起用预置组件或旧单计入", not {
        m["machine_id"]: m for m in matrix0["machines"]
    }["JIA"]["capabilities"][h.SEAL]["allowed"])
    report.check("乙台书目不能凭旧功能单计入现岗", not {
        m["machine_id"]: m for m in matrix0["machines"]
    }["YI"]["capabilities"][h.BIBLIOGRAPHY]["allowed"])

    # 2. Simplest valid handover.
    report.add("## 2. 最简单交接：甲读书目、乙核封签，条件齐备，准签")
    simple_dir = STATE_ROOT / "01-simple-valid"
    simple_store = h.HandoverStore(simple_dir)
    simple_state = h.initialize_ledger(simple_store, base, force=True)
    simple_req = {"id": "REQ-EH-SIMPLE", "hall_signer": "厅方值班长-秦"}
    simple_plan = h.plan_simple_handover(base, simple_req)
    report.check("最简交接计划可排程", simple_plan["status"] == "scheduled", ";".join(simple_plan["validation_errors"]))
    h.register_plan_request(simple_store, simple_state, simple_plan)
    simple_moves = [
        ("VOL-SIMPLE-1", "JIA", 0, "甲台用经实机启动证明的书目读头验书目"),
        ("VOL-SIMPLE-1", "TRANSFER-DESK", 2, "书目摘要完成，实件带原归属凭证移交"),
        ("VOL-SIMPLE-1", "YI", 3, "乙台用经实机启动证明的封签读头核封签"),
        ("VOL-SIMPLE-1", "HALL-HANDOVER", 6, "两项检查完成，进入整体交班复核"),
        ("VOL-SIMPLE-1", "PICKUP-DESK", 8, "厅方签名并开具领取单后交领取部门"),
    ]
    for vid, holder, beat, action in simple_moves:
        h.record_custody(simple_store, simple_state, vid, to_holder=holder, beat=beat, action=action)
    h.sign_hall(simple_store, simple_state, simple_req["id"], signer="厅方值班长-秦", beat=7)
    simple_orders = h.issue_pickup_orders(simple_store, simple_state, simple_req["id"], beat=8)
    simple_reopen = h.HandoverStore(simple_dir).load()
    simple_continuity = h.verify_protection_continuity(simple_reopen, simple_req["id"])
    report.check("最简交接在厅方签名后开出领取单", len(simple_orders) == 1 and simple_orders[0]["id"] == "PO-REQ-EH-SIMPLE-VOL-SIMPLE-1")
    report.check("最简交接重开后签名和保护均有效", h.verify_hall_signature(simple_reopen, simple_req["id"]) and simple_continuity["ok"])
    report.add(timeline_table(simple_plan))
    report.add("\n领取单：")
    report.code(simple_orders)

    # 3. YI rollback and wait.
    report.add("## 3. 乙台真实回退失去封签能力：同一请求候真正可接设备")
    rolled_back = h.with_yi_rollback(base, at_beat=2)
    rb_dir = STATE_ROOT / "02-yi-rollback-wait"
    rb_dir.mkdir(parents=True, exist_ok=True)
    (rb_dir / "rollback-fixture.json").write_text(json.dumps(rolled_back, ensure_ascii=False, indent=2), encoding="utf-8")
    rb_matrix = h.capability_matrix(rolled_back, 2)
    report.add(h.format_matrix_markdown(rb_matrix))
    rb_store = h.HandoverStore(rb_dir)
    rb_state = h.initialize_ledger(rb_store, rolled_back, force=True)
    blocked_plan = h.plan_simple_handover(
        rolled_back,
        {"id": "REQ-EH-YI-ROLLBACK", "bundle_id": "SET-BASE-JIA-YI", "start_beat": 2},
    )
    h.register_plan_request(rb_store, rb_state, blocked_plan)
    report.check("回退后原甲乙套被阻止", blocked_plan["status"] == "blocked")
    report.add("原请求用旧甲乙套的排程结果：")
    report.code({"status": blocked_plan["status"], "validation_errors": blocked_plan["validation_errors"]})

    wait_plan = h.plan_simple_handover(
        rolled_back,
        {
            "id": "REQ-EH-YI-ROLLBACK",
            "bundle_id": "SET-JIA-BEI-WAIT",
            "start_beat": 2,
            "role_earliest_beat": {h.SEAL: 6},
            "hall_signer": "厅方值班长-秦",
        },
    )
    report.check("改候第 6 拍经真机证明的 BEI 封签机后可排程", wait_plan["status"] == "scheduled", ";".join(wait_plan["validation_errors"]))
    h.register_plan_request(rb_store, rb_state, wait_plan)
    rb_moves = [
        ("VOL-SIMPLE-1", "JIA", 2, "甲台书目检查仍由有效真机证承担"),
        ("VOL-SIMPLE-1", "TRANSFER-DESK", 4, "等待真正可接封签设备"),
        ("VOL-SIMPLE-1", "BEI", 6, "备用封签机第 6 拍已有真机回执和生效审批"),
        ("VOL-SIMPLE-1", "HALL-HANDOVER", 9, "候接完成并复核"),
        ("VOL-SIMPLE-1", "PICKUP-DESK", 11, "签名后领取"),
    ]
    for vid, holder, beat, action in rb_moves:
        h.record_custody(rb_store, rb_state, vid, to_holder=holder, beat=beat, action=action)
    h.sign_hall(rb_store, rb_state, "REQ-EH-YI-ROLLBACK", signer="厅方值班长-秦", beat=10)
    rb_orders = h.issue_pickup_orders(rb_store, rb_state, "REQ-EH-YI-ROLLBACK", beat=11)
    rb_reopen = h.HandoverStore(rb_dir).load()
    report.check("回退候接案例最终领取单来自 BEI 路径", len(rb_orders) == 1)
    report.check("回退候接保护连续", h.verify_protection_continuity(rb_reopen, "REQ-EH-YI-ROLLBACK")["ok"])
    report.add(timeline_table(wait_plan))

    # 4. Shared material number / shared head conflict.
    report.add("## 4. 乙重新在岗，但甲乙读头编成同一物料号且两项必须同时做：无法交")
    conflict_fixture = h.with_yi_restored_shared_material(base, at_beat=6)
    conflict_dir = STATE_ROOT / "03-ab-shared-material"
    conflict_dir.mkdir(parents=True, exist_ok=True)
    (conflict_dir / "conflict-fixture.json").write_text(json.dumps(conflict_fixture, ensure_ascii=False, indent=2), encoding="utf-8")
    conflict_matrix = h.capability_matrix(conflict_fixture, 6)
    shared_device = next(d for d in conflict_matrix["physical_devices"] if d["physical_device_id"] == "DEV-AB-SHARED-ONE-HEAD")
    report.code({
        "JIA_capability_allowed": next(m for m in conflict_matrix["machines"] if m["machine_id"] == "JIA")["eligible_functions"],
        "YI_capability_allowed": next(m for m in conflict_matrix["machines"] if m["machine_id"] == "YI")["eligible_functions"],
        "shared_physical_device": shared_device,
        "unique_verification_device_count": conflict_matrix["unique_verification_device_count"],
    })
    conflict_plan = h.plan_ab_simultaneous_conflict(conflict_fixture, at_beat=6)
    conflict_store = h.HandoverStore(conflict_dir)
    conflict_state = h.initialize_ledger(conflict_store, conflict_fixture, force=True)
    h.register_plan_request(conflict_store, conflict_state, conflict_plan)
    report.check("同物料号/共用一支读头且强制同时办理时排程被阻止", conflict_plan["status"] == "blocked")
    report.check("冲突原因是单支读头时间重叠", any("RD-AB-SHARED" in e for e in conflict_plan["validation_errors"]))
    report.check("被阻止案例没有伪造保护会话或领取单", conflict_state["protection_sessions"] == [] and conflict_state["pickup_orders"] == {})
    report.add("排程器返回：")
    report.code({"status": conflict_plan["status"], "validation_errors": conflict_plan["validation_errors"]})

    # 5. Chosen B: two tool sets available profile.
    report.add("## 5. 所选 Method B 验收案例一：两套工具齐备，仍只实际占用一套")
    two_sets = copy.deepcopy(base)
    two_sets["tool_sets"] = [s for s in two_sets["tool_sets"] if s["id"] in {"SET-BASE-JIA-YI", "SET-GUI"}]
    b_two_request = {
        "id": "REQ-B-TWO-SETS",
        "old_wrapup_duration": 6,
        "new_credential_beat": 4,
        "hall_signer": "厅方值班长-秦",
        "volume_ids": ["VOL-OLD-1", "VOL-OLD-2", "VOL-NEW-1", "VOL-NEW-2"],
    }
    two_moves = [
        ("VOL-OLD-1", "PROTECTED-HANDOVER-SET", 0, "老卷一凭原归属凭证进入受保护套"),
        ("VOL-OLD-2", "PROTECTED-HANDOVER-SET", 0, "老卷二凭原归属凭证进入受保护套"),
        ("VOL-NEW-1", "NEW-STORAGE", 4, "刚来的新证到达，新件暂存"),
        ("VOL-NEW-2", "NEW-STORAGE", 4, "刚来的新证到达，新件暂存"),
        ("VOL-NEW-1", "JIA", 6, "新卷一转入甲台读书目"),
        ("VOL-NEW-2", "JIA", 6, "新卷二转入甲台读书目"),
        ("VOL-NEW-1", "YI", 7, "新卷一转入乙台核封签"),
        ("VOL-NEW-2", "YI", 8, "新卷二转入乙台核封签"),
        ("VOL-OLD-1", "HALL-HANDOVER", 9, "老卷完成整体交班复核"),
        ("VOL-OLD-2", "HALL-HANDOVER", 9, "老卷完成整体交班复核"),
        ("VOL-NEW-1", "HALL-HANDOVER", 9, "新卷完成身份与封签复核"),
        ("VOL-NEW-2", "HALL-HANDOVER", 9, "新卷完成身份与封签复核"),
    ]
    b_two = execute_b_case(
        report,
        dirname="04-b-two-sets-ready",
        title="两套工具齐备案例",
        fixture=two_sets,
        request=b_two_request,
        moves=two_moves,
        credential_events=[(4, "new_credential_arrived", "新证 CRED-NEW-ARRIVE-1 到达并登记")],
    )
    report.add(timeline_table(b_two["plan"]))
    report.add("\n实际设备占用：")
    report.add(occupancy_table(b_two["plan"]))
    used_resources = set(b_two["plan"]["occupancy"])
    report.check("Method B 没有占用第二套 SET-GUI 资源", not ({"RD-GUI-BIB", "RD-GUI-SEAL", "WP-GUI"} & used_resources), str(sorted(used_resources)))
    report.check("两套齐备案例新件领取时刻为第 12 拍", b_two["plan"]["pickup_issued_at_beat"] == 12)

    # 6. Chosen B: only one set and sufficient waiting / reopen replay.
    report.add("## 6. 所选 Method B 验收案例二：只够一套且等候窗口充分；补跑老卷/新证并可重开追持卷")
    one_set = copy.deepcopy(base)
    one_set["tool_sets"] = [s for s in one_set["tool_sets"] if s["id"] == "SET-BASE-JIA-YI"]
    base_bundle = one_set["tool_sets"][0]
    needed_readers = {binding["reader_id"] for binding in base_bundle["role_bindings"].values()}
    # The one-set acceptance profile removes all other registered reader sets;
    # work positions (including backups) remain registered by the lending desk.
    one_set["readers"] = [r for r in one_set["readers"] if r["id"] in needed_readers]
    b_one_request = {
        "id": "REQ-CUSTODY-REPLAY",
        "old_wrapup_duration": 5,
        "new_credential_beat": 4,
        "hall_signer": "厅方值班长-秦",
        "volume_ids": ["VOL-OLD-1", "VOL-OLD-2", "VOL-NEW-1", "VOL-NEW-2"],
    }
    one_moves = [
        ("VOL-OLD-1", "PROTECTED-HANDOVER-SET", 0, "尚未签收老卷一凭原归属凭证进入交班"),
        ("VOL-OLD-2", "PROTECTED-HANDOVER-SET", 0, "尚未签收老卷二凭原归属凭证进入交班"),
        ("VOL-NEW-1", "NEW-STORAGE", 4, "新证到达，未交新件暂存"),
        ("VOL-NEW-2", "NEW-STORAGE", 4, "新证到达，未交新件暂存"),
        ("VOL-NEW-1", "JIA", 5, "新卷一在新班转入甲台"),
        ("VOL-NEW-2", "JIA", 5, "新卷二在新班转入甲台"),
        ("VOL-NEW-1", "YI", 7, "新卷一转入乙台核封签"),
        ("VOL-NEW-2", "YI", 8, "新卷二转入乙台核封签"),
        ("VOL-OLD-1", "HALL-HANDOVER", 9, "老卷收尾后进入厅方整体交班"),
        ("VOL-OLD-2", "HALL-HANDOVER", 9, "老卷收尾后进入厅方整体交班"),
        ("VOL-NEW-1", "HALL-HANDOVER", 9, "新卷身份与封签均许可"),
        ("VOL-NEW-2", "HALL-HANDOVER", 9, "新卷身份与封签均许可"),
    ]
    b_one = execute_b_case(
        report,
        dirname="05-b-one-set-replay",
        title="只够一套的重开追卷案例",
        fixture=one_set,
        request=b_one_request,
        moves=one_moves,
        credential_events=[(4, "new_credential_arrived", "刚来的新证 CRED-NEW-ARRIVE-1 已登记")],
    )
    report.add(timeline_table(b_one["plan"]))
    report.add("\n实际设备占用：")
    report.add(occupancy_table(b_one["plan"]))
    report.add("\n" + h.format_resource_registry_markdown(one_set, b_one["plan"]))
    report.check("只够一套案例新件领取时刻为第 11 拍", b_one["plan"]["pickup_issued_at_beat"] == 11)
    report.check("只够一套案例只锁定 SET-BASE", {s["tool_set_id"] for s in b_one["reopened"]["protection_sessions"]} == {"SET-BASE-JIA-YI"})

    replay_state_dir = b_one["state_dir"]
    report.add("\n### 重开软件后的持卷追踪（新进程重新加载 JSON 台账）")
    reopened = h.HandoverStore(replay_state_dir).load()
    report.add(h.custody_trace_markdown(reopened))
    report.add("\nCLI 重开追踪输出：")
    report.command(["--state-dir", str(replay_state_dir), "trace"])
    report.add("\nCLI 保护/签名/领取单核验输出：")
    report.command(["--state-dir", str(replay_state_dir), "verify", "REQ-CUSTODY-REPLAY"])

    # 7. Method A comparison, not selected.
    report.add("## 7. 附：Method A 两套并行对照（用于说明为何本次选 B）")
    parallel_plan = h.plan_parallel_two_sets(
        base,
        {"id": "REQ-A-COMPARISON", "old_wrapup_duration": 6, "new_credential_beat": 0},
    )
    report.check("Method A 在两套不相交工具齐备时可并行", parallel_plan["status"] == "scheduled", ";".join(parallel_plan["validation_errors"]))
    report.check("Method A 同时保存两个保护会话", len(parallel_plan["protection_sessions"]) == 2)
    report.add(timeline_table(parallel_plan))
    report.add("\n对照结论：同工作量下 A 的新件领取时刻为第 "
               f"{parallel_plan['pickup_issued_at_beat']} 拍，B 标准案例为第 12 拍；"
               "A 更快但必须同时占两套物理不相交工具和工作位。当前降回旧版且只验证出一套时，"
               "选择 B 可在一套工具和充分等候窗口内完成，并保持保护连续。")

    report.write()
    print(f"wrote {RECORD_PATH}")
    print(f"state root: {STATE_ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
