# Agent 授权阶段验收记录

## 当前范围

本文件记录授权模块的当前证据，不改变既有 RoCEv2 基线验收。完整 G2 的容量曲线、S/SC 和完整 A01—A12 尚未完成，不能提前登记为 PASS。

## G0 基线校验

已完成：

- 当前源码可反向应用检查 `patches/csrna-rocev2-protection.patch`。
- `env/checksums.sha256` 中 161 个保留文件全部通过。
- 保留摘要行数为 DCQCN 14、PFC 10、RX 10、MS 10、BR 8、E10 144，与交接文档一致。
- 已定位 Write/Read 请求入口、原生 MR/MW 检查、MTT 和 payload DMA 之间的门控位置。

## 功能语义与资源布局

统一入口：

```bash
./scripts/run_auth.sh all
```

当前实际结果：

- C++ 配置加载及 A01/A02/A03/A04、A07/A08、A09、A10、A11 的功能语义测试通过。
- 覆盖未知会话、零长度、边界和空洞、原生守卫、权限衰减、父实例撤销、重新授权、多包逻辑完成、Reset、重叠对象及依赖深度。
- 独立 Python oracle 的配置、准入、权限、边界、父撤销和 Drain 自检通过。
- packed 布局生成及 manifest 对照通过：初始 F 配置为 281696 B SRAM、229376 B 片外记录。
- 汇总标记：`AUTH_CHECK=PASS scope=functional_semantics_and_layout`。

这些结果只证明功能语义和布局工具，不证明 Timing 性能。

## 端到端 RNIC 接入

接入内容：

- `enable_auth` 默认关闭；
- 管理配置加载；
- Write 首包和 Read 请求创建逻辑操作；
- 原生 MPT 检查后、MTT 前最终授权；
- Read/Write 完成、错误和 QP Reset 清理。

统一入口：

```bash
./scripts/run_auth.sh integrate
```

当前实际结果：

- 默认关闭授权时，Read/Write Timing 冒烟各完成 545 次操作，`check_timing_rc.py` 通过。
- 统一端到端用例获得 `AUTH_INTEGRATION=PASS`：
  - 默认关闭的固定 Read/Write 各 4 次成功；
  - 授权允许的 Read/Write 各 4 次成功，digest 和 guard 正确；
  - 空授权 Read 与只读授权 Write 各 4 次均被拒绝，未观察到未授权 payload 效果；
  - 双包 8192 B Write 与多段 8192 B Read Response 均成功，既有保护检查通过，日志只有 `AUTH_ADMIT`。
- 多包开发中曾发现 MR 从 4096 B 扩展到 8192 B 后配置不匹配，授权按设计拒绝；使用实际请求重新生成配置后复测通过。

这些结果证明当前同步功能门控在所列场景有效，不证明异步撤销竞态、Timing 缓存或容量性能。

默认关闭授权的 QP 回归中，`analysis/check_qp.py` 已通过，覆盖 QP 状态转换、非法属性拒绝、ERR/RESET 和 SQD 恢复。默认关闭的完整保护回归中，`analysis/check_protection.py` 的 21 个场景及 `analysis/check_rocev2_pcap.py` 的独立协议检查全部通过，包括 key/PD/权限、MR 边界、跨页、多包和隔离矩阵。

## G2 第一阶段 Timing F

统一入口：

```bash
./scripts/run_auth.sh timing
```

当前实际结果：

- `AUTH_ENGINE=PASS`：11 组引擎测试覆盖 miss 等待真实响应、hit、原生拒绝、32 miss、64 待准入、8 栅栏、元数据重试、候选撤销、父撤销、Drain、Reset 和损坏元数据拒绝。
- `AUTH_TIMING=PASS`：
  - Timing 模式允许 Read/Write 各 4 次成功；
  - 空授权 Read 与只读授权 Write 拒绝；
  - 双包 Write 和多段 Read Response 通过；
  - 允许场景均出现 `AUTH_METADATA_ISSUE` 和 `AUTH_METADATA_RESPONSE`。
- 默认关闭冒烟在新增 Timing 代码后仍各完成 545 次操作。

上述结果证明初版 Timing 元数据路径、有限队列和局部撤销协议有效，不等于完整 SRAM bank 时序、全部 A01—A12 或容量曲线验收完成。

## 目录时序与 A01—A12 组件语义

- 当前状态目录按 4 bank、每 bank 一读一写和 2 cycle 读延迟推进，撤销目录写与读取保持顺序。
- 动态 `installGrant` 和对象退休已实现；对象复用要求相关授权全部撤销并 Drain。
- A01—A12 的组件定向语义均已覆盖，包括缓存替换快照、共享描述独立撤销、晚到元数据、重新授权、对象退休和背压后恢复。

## 完整 RNIC 多主体与动态管理

- 完整配置由真实探测生成并同时通过 C++ 装载和 Python 独立解析：80 个主体、256 个 `native_segment` 对象、3072 条授权。真实布局为 8 个独立 2 MiB MR，每 MR 32 个不重叠的 64 KiB 对象；旧 4 KiB 共享别名仅保留独立验证。
- U01：三端分别完成 86/87/83 次，合计 256 次授权操作全部成功，目标 `objects=256 guards=8 errors=0`。
- U04：先完成 2048 次覆盖预热（666/691/691），再在测量窗口完成 4096 次操作（1382/1383/1331），全部成功且校验为 0 错误。
- H04：先完成 2048 次覆盖预热，再在测量窗口完成 8192 次操作（2765/2765/2662），全部成功且校验为 0 错误。
- U04/H04 的覆盖阶段不计入测量集合；测量统计分别核对实际主体、对象、grant 和分布，真实 `(rkey,vaddr,len)` 与 op/grant 一一对应。
- 阶段 A 已定位并修复长序列停滞：host poll 清除 CQE 后没有通知设备，`postCompletion` 把历史累计完成数误当当前占用并在 128 后关闭 CQ；现在 `ibv_poll_cpl` 通过 KFD poll 通知真实释放，容量仍保持 128。原 200 次单 QP 动态 Read 已通过，CQ、DMA、授权和 Read credit 结束值均为 0。
- 同步 `SubmitResult::Denied` 曾错误返回 Wait，绕过 NAK、错误退休及目标 Read credit 释放；现在直接进入既有拒绝路径。最新 512 次四轮动态 Read/Write 均为 507 成功、5 个撤销期失败，所有请求均有终态。每轮 drain/install 和结束点的 live、pending、miss、fence、DMA、CQ 与 Read credit 均为 0，证据见 `results/auth/phase-a-stress-dynamic-{read,write}-512-resources.log`。
- CQ poll 只在 `ibv_poll_cpl()` 实际取得 CQE（当前 `cnt > 0`）时调用 `HGKFD_IOC_POLL_CQ`，空轮询不调用。该 ioctl 没有独立硬件 Timing 延迟参数，但 guest 执行 ioctl 和 `write_cmd()` 等待指令会消耗 gem5 时间，不能描述为零仿真耗时。
- 512 次压测中的撤销期 NAK 通过非致命错误 CQE 返回，QP 不重置，后续 WR 在新授权下继续。原 200 次动态 Read 的管理事件落在数据窗口之前，所以应用失败为 0；512 次轨迹把四轮撤销显式放入数据窗口，所以 Read/Write 分别记录 4/5 个真实失败，二者不矛盾。

这些是完整 RNIC 多主体功能场景，不等同于 256 个独立对象的完整容量曲线。256 个独立对象关系由组件容量实验覆盖。

## F 组件容量实验

统一入口：

```bash
./scripts/run_auth.sh capacity
```

正式样本量下，`AUTH_CAPACITY=PASS cases=24` 和 `AUTH_CAPACITY_CHECK=PASS cases=24`：

- 每组预热 16384、测量 131072 条合法 Read；四个工作集×均匀/热点×三个种子，共 24 次组件运行。
- 所有计划请求均完成，未授权拒绝为 0，最终 pending、miss 和 admitted operation 均归零。
- 在当前校准的 50% 参考注入率下，24 组均未出现背压，因此这些结果不构成过载或稳态队列结论。
- 均匀模式的元数据读取量随工作集增大显著上升；固定热点模式读取量明显低于均匀模式，符合缓存局部性预期。

当前只有组件级容量证据，没有 80 QP 完整 RNIC 的容量曲线或应用 goodput 结论。

## 当前证据文件

- 功能语义：`results/auth/unit/summary.log`。
- Timing F：`results/auth/timing/summary.log`。
- 组件容量：`results/auth/capacity-v01/summary.csv`、`results/auth/capacity-v01/summary.log`。
- 多主体：`results/auth-full-u01/`、`results/auth-full-u04/`、`results/auth-full-h04/`；生成配置为 `results/auth/full-generated.conf`。
- 动态管理：`results/auth-dynamic-read-v2/`、`results/auth-dynamic-write-v2/`。
- 端到端汇总：`results/auth/integration/summary.log`。
- 默认关闭冒烟：`results/auth/integration/off-smoke-check.log`、`results/auth/integration/off-smoke-g2-check.log`。
- 保护与独立 pcap：`results/auth/integration/protection-check.log`、`protection-pcap-check.log`。
- QP 生命周期：`results/auth/integration/qp-check.log`。
- packed 布局：`results/auth/layout.json`。
- 更新后的 `env/checksums.sha256` 覆盖 161 个保留文件，全部校验通过；结果见 `results/auth/integration/checksums-check.log`。

## 阶段 B 冻结的真实寻址口径

- 完整 RNIC 布局固定为 8 个独立 2 MiB 原生 MR，每 MR 32 个不重叠的 64 KiB 对象，共 256 个对象、16 MiB 数据区。旧 4 KiB `shared_alias` 实现及测试保留，仅用于共享物理区授权，不参与本布局的对象覆盖声明。
- 目标侧仅使用真实报文 `(rkey, vaddr, len)`、原生 MPT 和受保护配置选择对象，不接收测试程序 object id。MPT 后按 `(rkey, PD)` 找 MR 槽组，再以 `offset >> 16` 直接索引对象并检查对象范围和 grant；同 MR 跨界请求必须拒绝。
- 直接对象索引固定计 1 个 RNIC clock cycle；原生 MPT/MTT、grant 元数据、目录和 DMA 延迟分别计算。后续 F/S/SC 必须沿用相同映射与开销模型。
- 覆盖预热与测量严格分离：U04/H04 各先执行 2048 次覆盖，测量窗口分别执行 4096/8192 次。统计只纳入覆盖阶段之后的请求，并分别报告实际主体、对象、grant 和分布。

## 当前暂停项（不得作为通过记录）

- mode=103 的 Write 负例中，80 次同 MR 跨界请求均出现设备拒绝，但 165 个对象的 Write 校验仍显示初始模式。源 payload、raddr、`mrStart` 和 `mttIdx` 已核实正确，目标授权 live=0，实际落盘原因仍在定位。该负例不通过。
- `mw-timing` 独立回归超过 20 分钟无新日志，已停止并保留为未解决项，不计入通过。
- 干净恢复、最终补丁/checksum 更新和最终验收尚未完成，当前仿真后台任务已全部暂停。

## 后续硬条件

- F Timing 元数据必须由真实响应推进。
- A01—A12 全部通过后，才可声明对应方案的安全语义完整。
- 容量实验必须同预算、同 trace，并保留全部请求去向和资源账本。
- 默认关闭授权时，既有冻结行为必须保持。
