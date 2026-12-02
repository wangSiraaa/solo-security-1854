# 东馆读件台降回旧版：馆际隔离柜交接试办记录

## 自动核对点

- ✅ 甲台仅验书目有完整真机证和生效审批
- ✅ 乙台仅核封签有完整真机证和生效审批
- ✅ 甲台封签不能凭未起用预置组件或旧单计入
- ✅ 乙台书目不能凭旧功能单计入现岗
- ✅ 最简交接计划可排程
- ✅ 最简交接在厅方签名后开出领取单
- ✅ 最简交接重开后签名和保护均有效
- ✅ 回退后原甲乙套被阻止
- ✅ 改候第 6 拍经真机证明的 BEI 封签机后可排程
- ✅ 回退候接案例最终领取单来自 BEI 路径
- ✅ 回退候接保护连续
- ✅ 同物料号/共用一支读头且强制同时办理时排程被阻止
- ✅ 冲突原因是单支读头时间重叠
- ✅ 被阻止案例没有伪造保护会话或领取单
- ✅ 两套工具齐备案例：Method B 排程成功
- ✅ 两套工具齐备案例：重开后厅方签名仍有效
- ✅ 两套工具齐备案例：保护区间连续无缺口（[]）
- ✅ 两套工具齐备案例：四张/全部合格卷均有领取单（orders=4）
- ✅ Method B 没有占用第二套 SET-GUI 资源（['RD-JIA-BIB', 'RD-YI-SEAL', 'WP-JIA', 'WP-YI']）
- ✅ 两套齐备案例新件领取时刻为第 12 拍
- ✅ 只够一套的重开追卷案例：Method B 排程成功
- ✅ 只够一套的重开追卷案例：重开后厅方签名仍有效
- ✅ 只够一套的重开追卷案例：保护区间连续无缺口（[]）
- ✅ 只够一套的重开追卷案例：四张/全部合格卷均有领取单（orders=4）
- ✅ 只够一套案例新件领取时刻为第 11 拍
- ✅ 只够一套案例只锁定 SET-BASE
- ✅ Method A 在两套不相交工具齐备时可并行
- ✅ Method A 同时保存两个保护会话


本记录由 `scripts/run_handover_pilot.py` 实际调用 `museum_update.handover` 生成。时间使用确定性的维护拍（1 拍可解释为 1 分钟），区间为半开区间 `[start,end)`；所有台账写入 `state/handover-pilot/`，重开进程后可按事件和持卷记录追出当时持有人。

## 策略选择

**本次验收选择 Method B：在受保护共用/互补工具套上先完成老件，再连续切到新班。** 东馆乙台已真实回退、现场可能只有一套经真机证齐备的 `SET-BASE-JIA-YI`；Method B 只占一套工具，旧件收尾期间保护会话不结束，切班时以同一会话的阶段区间续接，因此不会出现“从未保存任何有效保护”的间隙。Method A（两套物理不相交工具短时并行）也已实现并由单元测试覆盖，文末给出同工作量对照，但不作为本次验收路径。

## 1. 维护端能力核算：实机摘要 × 生效审批 × 物理端口

## 逐台能力与可接时段（第 0 拍）

| 机器 | 位置 / 端口 | 验书目（真机证 + 生效审批） | 核封签（真机证 + 生效审批） | 读头/物理设备 | 可接时段 |
| --- | --- | --- | --- | --- | --- |
| 甲台 `JIA` | 东馆读件台 A 位<br>`tcp://10.31.8.11:8443` | ✅ SUM-JIA-BIB-01 / R-JIA-BOOT-0001；审批 APR-EH-JIA-BIB-202612；时段 [0,24) | ⛔ 实机摘要 SUM-JIA-BIB-01 的核借件封签结果为 not-proven；第 0 拍没有正在生效的核借件封签功能审批；预置组件 PRESET-JIA-SEAL-01 已安装但未起用，不能提前计入现岗能力 | `DEV-JIA-BIB-HEAD` | [0,24) |
| 乙台 `YI` | 东馆读件台 B 位<br>`tcp://10.31.8.12:8443` | ⛔ 实机摘要 SUM-YI-SEAL-01 的验书目结果为 not-proven；第 0 拍没有正在生效的验书目功能审批；预置组件 PRESET-YI-BIB-01 已安装但未起用，不能提前计入现岗能力 | ✅ SUM-YI-SEAL-01 / R-YI-BOOT-0002；审批 APR-EH-YI-SEAL-202612；时段 [0,24) | `DEV-YI-SEAL-HEAD` | [0,24) |
| 隔离柜受保护共用台 `GUI` | 东馆隔离保全柜 G 共用工位<br>`tcp://10.31.9.10:8443` | ✅ SUM-GUI-ALL-01 / R-GUI-BOOT-0003；审批 APR-GUI-BIB-202612；时段 [0,32) | ✅ SUM-GUI-ALL-01 / R-GUI-BOOT-0003；审批 APR-GUI-SEAL-202612；时段 [0,32) | `DEV-GUI-BIB-HEAD, DEV-GUI-SEAL-HEAD` | [0,32) |
| 馆际交接第二套并行台 `DING` | 东馆隔离柜 D 并行工位<br>`tcp://10.31.9.20:8443` | ✅ SUM-DING-ALL-01 / R-DING-BOOT-0004；审批 APR-DING-BIB-202612；时段 [0,32) | ✅ SUM-DING-ALL-01 / R-DING-BOOT-0004；审批 APR-DING-SEAL-202612；时段 [0,32) | `DEV-DING-BIB-HEAD, DEV-DING-SEAL-HEAD` | [0,32) |
| 备用封签机 `BEI` | 领卷部门备用工作位 WP-SPARE-SEAL<br>`tcp://10.31.8.31:8443` | ⛔ 没有不晚于当前拍的实机读件摘要；第 0 拍没有正在生效的验书目功能审批 | ⛔ 没有不晚于当前拍的实机读件摘要；第 0 拍没有正在生效的核借件封签功能审批 | `DEV-BEI-SEAL-HEAD` | [6,32) |

登记台数=5；按物理读头去重后的验卷设备数=7。 同一物理读头被多台引用时只计一台；同一物料号本身不等于同一物理设备。


实际 CLI 输出：

`$ python3 -m museum_update.handover matrix --fixture inputs/handover-east-hall.json --at-beat 0`

```text
## 逐台能力与可接时段（第 0 拍）

| 机器 | 位置 / 端口 | 验书目（真机证 + 生效审批） | 核封签（真机证 + 生效审批） | 读头/物理设备 | 可接时段 |
| --- | --- | --- | --- | --- | --- |
| 甲台 `JIA` | 东馆读件台 A 位<br>`tcp://10.31.8.11:8443` | ✅ SUM-JIA-BIB-01 / R-JIA-BOOT-0001；审批 APR-EH-JIA-BIB-202612；时段 [0,24) | ⛔ 实机摘要 SUM-JIA-BIB-01 的核借件封签结果为 not-proven；第 0 拍没有正在生效的核借件封签功能审批；预置组件 PRESET-JIA-SEAL-01 已安装但未起用，不能提前计入现岗能力 | `DEV-JIA-BIB-HEAD` | [0,24) |
| 乙台 `YI` | 东馆读件台 B 位<br>`tcp://10.31.8.12:8443` | ⛔ 实机摘要 SUM-YI-SEAL-01 的验书目结果为 not-proven；第 0 拍没有正在生效的验书目功能审批；预置组件 PRESET-YI-BIB-01 已安装但未起用，不能提前计入现岗能力 | ✅ SUM-YI-SEAL-01 / R-YI-BOOT-0002；审批 APR-EH-YI-SEAL-202612；时段 [0,24) | `DEV-YI-SEAL-HEAD` | [0,24) |
| 隔离柜受保护共用台 `GUI` | 东馆隔离保全柜 G 共用工位<br>`tcp://10.31.9.10:8443` | ✅ SUM-GUI-ALL-01 / R-GUI-BOOT-0003；审批 APR-GUI-BIB-202612；时段 [0,32) | ✅ SUM-GUI-ALL-01 / R-GUI-BOOT-0003；审批 APR-GUI-SEAL-202612；时段 [0,32) | `DEV-GUI-BIB-HEAD, DEV-GUI-SEAL-HEAD` | [0,32) |
| 馆际交接第二套并行台 `DING` | 东馆隔离柜 D 并行工位<br>`tcp://10.31.9.20:8443` | ✅ SUM-DING-ALL-01 / R-DING-BOOT-0004；审批 APR-DING-BIB-202612；时段 [0,32) | ✅ SUM-DING-ALL-01 / R-DING-BOOT-0004；审批 APR-DING-SEAL-202612；时段 [0,32) | `DEV-DING-BIB-HEAD, DEV-DING-SEAL-HEAD` | [0,32) |
| 备用封签机 `BEI` | 领卷部门备用工作位 WP-SPARE-SEAL<br>`tcp://10.31.8.31:8443` | ⛔ 没有不晚于当前拍的实机读件摘要；第 0 拍没有正在生效的验书目功能审批 | ⛔ 没有不晚于当前拍的实机读件摘要；第 0 拍没有正在生效的核借件封签功能审批 | `DEV-BEI-SEAL-HEAD` | [6,32) |

登记台数=5；按物理读头去重后的验卷设备数=7。 同一物理读头被多台引用时只计一台；同一物料号本身不等于同一物理设备。
```

## 2. 最简单交接：甲读书目、乙核封签，条件齐备，准签

| 操作 | 阶段 | 区间（拍） | 资源 |
| --- | --- | --- | --- |
| REQ-EH-SIMPLE-BIB | work | [0,2) | `RD-JIA-BIB`, `WP-JIA` |
| REQ-EH-SIMPLE-TRANSFER | transfer | [2,3) | — |
| REQ-EH-SIMPLE-SEAL | work | [3,5) | `RD-YI-SEAL`, `WP-YI` |
| REQ-EH-SIMPLE-CHECK | check | [5,6) | — |
| REQ-EH-SIMPLE-SIGN | hall_signature | [6,7) | — |
| REQ-EH-SIMPLE-PICKUP | pickup | [7,8) | — |


领取单：

```json
[
  {
    "credential_id": "CRED-NEW-ARRIVE-1",
    "hall_signature_id": "SIG-REQ-EH-SIMPLE",
    "id": "PO-REQ-EH-SIMPLE-VOL-SIMPLE-1",
    "issued_beat": 8,
    "issued_by": "领卷部门-领取单台",
    "request_id": "REQ-EH-SIMPLE",
    "status": "issued",
    "title": "最简单交接测试卷",
    "volume_id": "VOL-SIMPLE-1"
  }
]
```

## 3. 乙台真实回退失去封签能力：同一请求候真正可接设备

## 逐台能力与可接时段（第 2 拍）

| 机器 | 位置 / 端口 | 验书目（真机证 + 生效审批） | 核封签（真机证 + 生效审批） | 读头/物理设备 | 可接时段 |
| --- | --- | --- | --- | --- | --- |
| 甲台 `JIA` | 东馆读件台 A 位<br>`tcp://10.31.8.11:8443` | ✅ SUM-JIA-BIB-01 / R-JIA-BOOT-0001；审批 APR-EH-JIA-BIB-202612；时段 [0,24) | ⛔ 实机摘要 SUM-JIA-BIB-01 的核借件封签结果为 not-proven；第 2 拍没有正在生效的核借件封签功能审批；预置组件 PRESET-JIA-SEAL-01 已安装但未起用，不能提前计入现岗能力 | `DEV-JIA-BIB-HEAD` | [0,24) |
| 乙台 `YI` | 东馆读件台 B 位<br>`tcp://10.31.8.12:8443` | ⛔ 实机摘要 SUM-YI-SEAL-ROLLBACK 的验书目结果为 not-proven；第 2 拍没有正在生效的验书目功能审批；预置组件 PRESET-YI-BIB-01 已安装但未起用，不能提前计入现岗能力 | ⛔ 实机摘要 SUM-YI-SEAL-ROLLBACK 的核借件封签结果为 absent；机器已真实回退/停用，核借件封签能力已丢失：rolled_back | `DEV-YI-SEAL-HEAD` | [0,24) |
| 隔离柜受保护共用台 `GUI` | 东馆隔离保全柜 G 共用工位<br>`tcp://10.31.9.10:8443` | ✅ SUM-GUI-ALL-01 / R-GUI-BOOT-0003；审批 APR-GUI-BIB-202612；时段 [0,32) | ✅ SUM-GUI-ALL-01 / R-GUI-BOOT-0003；审批 APR-GUI-SEAL-202612；时段 [0,32) | `DEV-GUI-BIB-HEAD, DEV-GUI-SEAL-HEAD` | [0,32) |
| 馆际交接第二套并行台 `DING` | 东馆隔离柜 D 并行工位<br>`tcp://10.31.9.20:8443` | ✅ SUM-DING-ALL-01 / R-DING-BOOT-0004；审批 APR-DING-BIB-202612；时段 [0,32) | ✅ SUM-DING-ALL-01 / R-DING-BOOT-0004；审批 APR-DING-SEAL-202612；时段 [0,32) | `DEV-DING-BIB-HEAD, DEV-DING-SEAL-HEAD` | [0,32) |
| 备用封签机 `BEI` | 领卷部门备用工作位 WP-SPARE-SEAL<br>`tcp://10.31.8.31:8443` | ⛔ 没有不晚于当前拍的实机读件摘要；第 2 拍没有正在生效的验书目功能审批 | ⛔ 没有不晚于当前拍的实机读件摘要；第 2 拍没有正在生效的核借件封签功能审批 | `DEV-BEI-SEAL-HEAD` | [6,32) |

登记台数=5；按物理读头去重后的验卷设备数=7。 同一物理读头被多台引用时只计一台；同一物料号本身不等于同一物理设备。

原请求用旧甲乙套的排程结果：

```json
{
  "status": "blocked",
  "validation_errors": [
    "REQ-EH-YI-ROLLBACK-SEAL 需要 seal_check（核借件封签），但 YI 不具备现岗真机证：实机摘要 SUM-YI-SEAL-ROLLBACK 的核借件封签结果为 absent；机器已真实回退/停用，核借件封签能力已丢失：rolled_back"
  ]
}
```

| 操作 | 阶段 | 区间（拍） | 资源 |
| --- | --- | --- | --- |
| REQ-EH-YI-ROLLBACK-BIB | work | [2,4) | `RD-JIA-BIB`, `WP-JIA` |
| REQ-EH-YI-ROLLBACK-TRANSFER | transfer | [4,5) | — |
| REQ-EH-YI-ROLLBACK-SEAL | work | [6,8) | `RD-BEI-SEAL`, `WP-SPARE-SEAL` |
| REQ-EH-YI-ROLLBACK-WAIT-SEAL | waiting | [5,6) | — |
| REQ-EH-YI-ROLLBACK-CHECK | check | [8,9) | — |
| REQ-EH-YI-ROLLBACK-SIGN | hall_signature | [9,10) | — |
| REQ-EH-YI-ROLLBACK-PICKUP | pickup | [10,11) | — |

## 4. 乙重新在岗，但甲乙读头编成同一物料号且两项必须同时做：无法交

```json
{
  "JIA_capability_allowed": [
    "bibliography_read"
  ],
  "YI_capability_allowed": [
    "seal_check"
  ],
  "shared_physical_device": {
    "capacity": 1,
    "machine_ids": [
      "JIA",
      "YI"
    ],
    "material_nos": [
      "MAT-READ-AB-SAME"
    ],
    "physical_device_id": "DEV-AB-SHARED-ONE-HEAD",
    "reader_ids": [
      "RD-AB-SHARED"
    ],
    "shared": true
  },
  "unique_verification_device_count": 6
}
```

排程器返回：

```json
{
  "status": "blocked",
  "validation_errors": [
    "资源 RD-AB-SHARED 被 REQ-AB-SAME-MATERIAL-SIMULTANEOUS-BIB 与 REQ-AB-SAME-MATERIAL-SIMULTANEOUS-SEAL 在 [6,8) 同时占用"
  ]
}
```

## 5. 所选 Method B 验收案例一：两套工具齐备，仍只实际占用一套

| 操作 | 阶段 | 区间（拍） | 资源 |
| --- | --- | --- | --- |
| REQ-B-TWO-SETS-OLD-WRAP | old_wrapup | [0,6) | `RD-JIA-BIB`, `RD-YI-SEAL`, `WP-JIA`, `WP-YI` |
| REQ-B-TWO-SETS-STORE-NEW | storage_guard | [6,6) | — |
| REQ-B-TWO-SETS-NEW-BIB | new_work | [6,8) | `RD-JIA-BIB`, `WP-JIA` |
| REQ-B-TWO-SETS-NEW-SEAL | new_work | [6,9) | `RD-YI-SEAL`, `WP-YI` |
| REQ-B-TWO-SETS-NEW-CHECK | check | [9,10) | — |
| REQ-B-TWO-SETS-SIGN | hall_signature | [10,11) | — |
| REQ-B-TWO-SETS-PICKUP | pickup | [11,12) | — |


实际设备占用：

| 资源 | 实际忙区间 | 合计忙拍 | 计划内空闲拍 |
| --- | --- | --- | --- |
| `RD-JIA-BIB` | [0,8) | 8 | 4 |
| `RD-YI-SEAL` | [0,9) | 9 | 3 |
| `WP-JIA` | [0,8) | 8 | 4 |
| `WP-YI` | [0,9) | 9 | 3 |

## 6. 所选 Method B 验收案例二：只够一套且等候窗口充分；补跑老卷/新证并可重开追持卷

| 操作 | 阶段 | 区间（拍） | 资源 |
| --- | --- | --- | --- |
| REQ-CUSTODY-REPLAY-OLD-WRAP | old_wrapup | [0,5) | `RD-JIA-BIB`, `RD-YI-SEAL`, `WP-JIA`, `WP-YI` |
| REQ-CUSTODY-REPLAY-STORE-NEW | storage_guard | [5,5) | — |
| REQ-CUSTODY-REPLAY-NEW-BIB | new_work | [5,7) | `RD-JIA-BIB`, `WP-JIA` |
| REQ-CUSTODY-REPLAY-NEW-SEAL | new_work | [5,8) | `RD-YI-SEAL`, `WP-YI` |
| REQ-CUSTODY-REPLAY-NEW-CHECK | check | [8,9) | — |
| REQ-CUSTODY-REPLAY-SIGN | hall_signature | [9,10) | — |
| REQ-CUSTODY-REPLAY-PICKUP | pickup | [10,11) | — |


实际设备占用：

| 资源 | 实际忙区间 | 合计忙拍 | 计划内空闲拍 |
| --- | --- | --- | --- |
| `RD-JIA-BIB` | [0,7) | 7 | 4 |
| `RD-YI-SEAL` | [0,8) | 8 | 3 |
| `WP-JIA` | [0,7) | 7 | 4 |
| `WP-YI` | [0,8) | 8 | 3 |


### 领卷部门资源登记、共享关系与空闲拍

| 类型 | 资源 | 物料/属性 | 共享机器 | 计划忙拍 | 空闲拍 | 空闲区间 |
| --- | --- | --- | --- | --- | --- | --- |
| 读头 | `RD-JIA-BIB` | 物料 `MAT-BIB-HEAD-JIA`；物理设备 `DEV-JIA-BIB-HEAD`；容量 1 | JIA | 7 | 4 | [7,11) |
| 读头 | `RD-YI-SEAL` | 物料 `MAT-SEAL-HEAD-YI`；物理设备 `DEV-YI-SEAL-HEAD`；容量 1 | YI | 8 | 3 | [8,11) |
| 工作位 | `WP-JIA` | 甲台工作位；主用；容量 1 | — | 7 | 4 | [7,11) |
| 工作位 | `WP-YI` | 乙台工作位；主用；容量 1 | — | 8 | 3 | [8,11) |
| 工作位 | `WP-GUI` | 隔离柜受保护共用工作位；主用/受保护；容量 1 | — | 0 | 11 | [0,11)（本计划未占用） |
| 工作位 | `WP-DING` | 第二套并行工作位；主用；容量 1 | — | 0 | 11 | [0,11)（本计划未占用） |
| 工作位 | `WP-SPARE-SEAL` | 备用封签工作位；备用；容量 1 | — | 0 | 11 | [0,11)（本计划未占用） |
| 工作位 | `WP-SPARE-GUI` | 备用隔离工作位；备用；容量 1 | — | 0 | 11 | [0,11)（本计划未占用） |


### 重开软件后的持卷追踪（新进程重新加载 JSON 台账）

## 重开台账后的持卷追踪

| 拍 | 卷 | 动作 | 交出方 → 持有方 | 凭证 |
| --- | --- | --- | --- | --- |
| 0 | `VOL-OLD-1` | 尚未签收老卷一凭原归属凭证进入交班 | OLD-SHIFT-LIN → **PROTECTED-HANDOVER-SET** | `CRED-ORIG-OLD-1` |
| 0 | `VOL-OLD-2` | 尚未签收老卷二凭原归属凭证进入交班 | OLD-SHIFT-ZHOU → **PROTECTED-HANDOVER-SET** | `CRED-ORIG-OLD-2` |
| 4 | `VOL-NEW-1` | 新证到达，未交新件暂存 | LENDING-INTAKE → **NEW-STORAGE** | `CRED-NEW-ARRIVE-1` |
| 4 | `VOL-NEW-2` | 新证到达，未交新件暂存 | LENDING-INTAKE → **NEW-STORAGE** | `CRED-NEW-ARRIVE-1` |
| 5 | `VOL-NEW-1` | 新卷一在新班转入甲台 | NEW-STORAGE → **JIA** | `CRED-NEW-ARRIVE-1` |
| 5 | `VOL-NEW-2` | 新卷二在新班转入甲台 | NEW-STORAGE → **JIA** | `CRED-NEW-ARRIVE-1` |
| 7 | `VOL-NEW-1` | 新卷一转入乙台核封签 | JIA → **YI** | `CRED-NEW-ARRIVE-1` |
| 8 | `VOL-NEW-2` | 新卷二转入乙台核封签 | JIA → **YI** | `CRED-NEW-ARRIVE-1` |
| 9 | `VOL-OLD-1` | 老卷收尾后进入厅方整体交班 | PROTECTED-HANDOVER-SET → **HALL-HANDOVER** | `CRED-ORIG-OLD-1` |
| 9 | `VOL-OLD-2` | 老卷收尾后进入厅方整体交班 | PROTECTED-HANDOVER-SET → **HALL-HANDOVER** | `CRED-ORIG-OLD-2` |
| 9 | `VOL-NEW-1` | 新卷身份与封签均许可 | YI → **HALL-HANDOVER** | `CRED-NEW-ARRIVE-1` |
| 9 | `VOL-NEW-2` | 新卷身份与封签均许可 | YI → **HALL-HANDOVER** | `CRED-NEW-ARRIVE-1` |
| 11 | `VOL-OLD-1` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-ORIG-OLD-1` |
| 11 | `VOL-OLD-2` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-ORIG-OLD-2` |
| 11 | `VOL-NEW-1` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-NEW-ARRIVE-1` |
| 11 | `VOL-NEW-2` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-NEW-ARRIVE-1` |

### 关键拍点的当时持有人

- 第 0 拍：VOL-NEW-1=LENDING-INTAKE；VOL-NEW-2=LENDING-INTAKE；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 4 拍：VOL-NEW-1=NEW-STORAGE；VOL-NEW-2=NEW-STORAGE；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 5 拍：VOL-NEW-1=JIA；VOL-NEW-2=JIA；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 6 拍：VOL-NEW-1=JIA；VOL-NEW-2=JIA；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 7 拍：VOL-NEW-1=YI；VOL-NEW-2=JIA；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 8 拍：VOL-NEW-1=YI；VOL-NEW-2=YI；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 9 拍：VOL-NEW-1=HALL-HANDOVER；VOL-NEW-2=HALL-HANDOVER；VOL-OLD-1=HALL-HANDOVER；VOL-OLD-2=HALL-HANDOVER；VOL-SIMPLE-1=LENDING-INTAKE
- 第 11 拍：VOL-NEW-1=PICKUP-DESK；VOL-NEW-2=PICKUP-DESK；VOL-OLD-1=PICKUP-DESK；VOL-OLD-2=PICKUP-DESK；VOL-SIMPLE-1=LENDING-INTAKE
- 第 12 拍：VOL-NEW-1=PICKUP-DESK；VOL-NEW-2=PICKUP-DESK；VOL-OLD-1=PICKUP-DESK；VOL-OLD-2=PICKUP-DESK；VOL-SIMPLE-1=LENDING-INTAKE


CLI 重开追踪输出：

`$ python3 -m museum_update.handover --state-dir /workspace/state/handover-pilot/05-b-one-set-replay trace`

```text
## 重开台账后的持卷追踪

| 拍 | 卷 | 动作 | 交出方 → 持有方 | 凭证 |
| --- | --- | --- | --- | --- |
| 0 | `VOL-OLD-1` | 尚未签收老卷一凭原归属凭证进入交班 | OLD-SHIFT-LIN → **PROTECTED-HANDOVER-SET** | `CRED-ORIG-OLD-1` |
| 0 | `VOL-OLD-2` | 尚未签收老卷二凭原归属凭证进入交班 | OLD-SHIFT-ZHOU → **PROTECTED-HANDOVER-SET** | `CRED-ORIG-OLD-2` |
| 4 | `VOL-NEW-1` | 新证到达，未交新件暂存 | LENDING-INTAKE → **NEW-STORAGE** | `CRED-NEW-ARRIVE-1` |
| 4 | `VOL-NEW-2` | 新证到达，未交新件暂存 | LENDING-INTAKE → **NEW-STORAGE** | `CRED-NEW-ARRIVE-1` |
| 5 | `VOL-NEW-1` | 新卷一在新班转入甲台 | NEW-STORAGE → **JIA** | `CRED-NEW-ARRIVE-1` |
| 5 | `VOL-NEW-2` | 新卷二在新班转入甲台 | NEW-STORAGE → **JIA** | `CRED-NEW-ARRIVE-1` |
| 7 | `VOL-NEW-1` | 新卷一转入乙台核封签 | JIA → **YI** | `CRED-NEW-ARRIVE-1` |
| 8 | `VOL-NEW-2` | 新卷二转入乙台核封签 | JIA → **YI** | `CRED-NEW-ARRIVE-1` |
| 9 | `VOL-OLD-1` | 老卷收尾后进入厅方整体交班 | PROTECTED-HANDOVER-SET → **HALL-HANDOVER** | `CRED-ORIG-OLD-1` |
| 9 | `VOL-OLD-2` | 老卷收尾后进入厅方整体交班 | PROTECTED-HANDOVER-SET → **HALL-HANDOVER** | `CRED-ORIG-OLD-2` |
| 9 | `VOL-NEW-1` | 新卷身份与封签均许可 | YI → **HALL-HANDOVER** | `CRED-NEW-ARRIVE-1` |
| 9 | `VOL-NEW-2` | 新卷身份与封签均许可 | YI → **HALL-HANDOVER** | `CRED-NEW-ARRIVE-1` |
| 11 | `VOL-OLD-1` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-ORIG-OLD-1` |
| 11 | `VOL-OLD-2` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-ORIG-OLD-2` |
| 11 | `VOL-NEW-1` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-NEW-ARRIVE-1` |
| 11 | `VOL-NEW-2` | 领取单已签发，实卷交领取部门 | HALL-HANDOVER → **PICKUP-DESK** | `CRED-NEW-ARRIVE-1` |

### 关键拍点的当时持有人

- 第 0 拍：VOL-NEW-1=LENDING-INTAKE；VOL-NEW-2=LENDING-INTAKE；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 4 拍：VOL-NEW-1=NEW-STORAGE；VOL-NEW-2=NEW-STORAGE；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 5 拍：VOL-NEW-1=JIA；VOL-NEW-2=JIA；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 6 拍：VOL-NEW-1=JIA；VOL-NEW-2=JIA；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 7 拍：VOL-NEW-1=YI；VOL-NEW-2=JIA；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 8 拍：VOL-NEW-1=YI；VOL-NEW-2=YI；VOL-OLD-1=PROTECTED-HANDOVER-SET；VOL-OLD-2=PROTECTED-HANDOVER-SET；VOL-SIMPLE-1=LENDING-INTAKE
- 第 9 拍：VOL-NEW-1=HALL-HANDOVER；VOL-NEW-2=HALL-HANDOVER；VOL-OLD-1=HALL-HANDOVER；VOL-OLD-2=HALL-HANDOVER；VOL-SIMPLE-1=LENDING-INTAKE
- 第 11 拍：VOL-NEW-1=PICKUP-DESK；VOL-NEW-2=PICKUP-DESK；VOL-OLD-1=PICKUP-DESK；VOL-OLD-2=PICKUP-DESK；VOL-SIMPLE-1=LENDING-INTAKE
- 第 12 拍：VOL-NEW-1=PICKUP-DESK；VOL-NEW-2=PICKUP-DESK；VOL-OLD-1=PICKUP-DESK；VOL-OLD-2=PICKUP-DESK；VOL-SIMPLE-1=LENDING-INTAKE
```


CLI 保护/签名/领取单核验输出：

`$ python3 -m museum_update.handover --state-dir /workspace/state/handover-pilot/05-b-one-set-replay verify REQ-CUSTODY-REPLAY`

```text
{
  "hall_signature_valid": true,
  "pickup_orders": [
    {
      "credential_id": "CRED-NEW-ARRIVE-1",
      "hall_signature_id": "SIG-REQ-CUSTODY-REPLAY",
      "id": "PO-REQ-CUSTODY-REPLAY-VOL-NEW-1",
      "issued_beat": 11,
      "issued_by": "领卷部门-领取单台",
      "request_id": "REQ-CUSTODY-REPLAY",
      "status": "issued",
      "title": "新证随入馆际卷一",
      "volume_id": "VOL-NEW-1"
    },
    {
      "credential_id": "CRED-NEW-ARRIVE-1",
      "hall_signature_id": "SIG-REQ-CUSTODY-REPLAY",
      "id": "PO-REQ-CUSTODY-REPLAY-VOL-NEW-2",
      "issued_beat": 11,
      "issued_by": "领卷部门-领取单台",
      "request_id": "REQ-CUSTODY-REPLAY",
      "status": "issued",
      "title": "新证随入馆际卷二",
      "volume_id": "VOL-NEW-2"
    },
    {
      "credential_id": "CRED-ORIG-OLD-1",
      "hall_signature_id": "SIG-REQ-CUSTODY-REPLAY",
      "id": "PO-REQ-CUSTODY-REPLAY-VOL-OLD-1",
      "issued_beat": 11,
      "issued_by": "领卷部门-领取单台",
      "request_id": "REQ-CUSTODY-REPLAY",
      "status": "issued",
      "title": "旧交班未签收老卷一",
      "volume_id": "VOL-OLD-1"
    },
    {
      "credential_id": "CRED-ORIG-OLD-2",
      "hall_signature_id": "SIG-REQ-CUSTODY-REPLAY",
      "id": "PO-REQ-CUSTODY-REPLAY-VOL-OLD-2",
      "issued_beat": 11,
      "issued_by": "领卷部门-领取单台",
      "request_id": "REQ-CUSTODY-REPLAY",
      "status": "issued",
      "title": "旧交班未签收老卷二",
      "volume_id": "VOL-OLD-2"
    }
  ],
  "protection_continuity": {
    "covered_end": 11,
    "covered_start": 0,
    "gaps": [],
    "ok": true,
    "sessions": 1
  },
  "request_id": "REQ-CUSTODY-REPLAY"
}
```

## 7. 附：Method A 两套并行对照（用于说明为何本次选 B）

| 操作 | 阶段 | 区间（拍） | 资源 |
| --- | --- | --- | --- |
| REQ-A-COMPARISON-OLD-PARALLEL | old_parallel | [0,6) | `RD-GUI-BIB`, `RD-GUI-SEAL`, `WP-GUI` |
| REQ-A-COMPARISON-NEW-BIB-PARALLEL | new_parallel | [0,2) | `RD-DING-BIB`, `WP-DING` |
| REQ-A-COMPARISON-NEW-SEAL-PARALLEL | new_parallel | [2,5) | `RD-DING-SEAL`, `WP-DING` |
| REQ-A-COMPARISON-NEW-CHECK-PARALLEL | check | [5,6) | — |
| REQ-A-COMPARISON-SIGN | hall_signature | [6,7) | — |
| REQ-A-COMPARISON-PICKUP | pickup | [7,8) | — |


对照结论：同工作量下 A 的新件领取时刻为第 8 拍，B 标准案例为第 12 拍；A 更快但必须同时占两套物理不相交工具和工作位。当前降回旧版且只验证出一套时，选择 B 可在一套工具和充分等候窗口内完成，并保持保护连续。
