# 当前完整版本与新聊天交接

## 唯一工程基线

- 工作目录：任意克隆位置；脚本以自身位置推导仓库根目录。
- 主线：csRNA + gem5 Timing RNIC 的 RoCEv2 仿真环境。
- 上游提交：`5270d51c584055fb21f05602d624c2bcfb4184c7`。
- 完整源码补丁：`patches/csrna-rocev2-protection.patch`。
- 当前二进制：`model/csrna/build/X86/gem5.opt`。
- 保留旧 DCQCN、PFC、RX、MS、BR 和 RoCEv2 基线；不要用旧快照覆盖当前有意修改。

## 阶段 A：动态生命周期与资源守恒（已完成）

- CQ 停滞根因：host poll 已释放 CQE，但设备未收到释放通知，`postCompletion` 把历史累计数当成当前占用，在默认 128 容量后误关 CQ。现在仅在实际 poll 到 CQE 时通过 `HGKFD_IOC_POLL_CQ` 释放；空轮询不触发 ioctl。
- 同步 Deny 根因：`authorizeRequest()` 曾把同步 `SubmitResult::Denied` 错误返回 Wait，绕过 NAK、错误退休和目标 Read credit 释放。现在直接进入既有拒绝路径。
- 原 200 次单 QP 动态 Read 已通过，结束点 CQ、DMA、授权和 Read credit 均为 0。
- 最新 512 次四轮动态压测：Read/Write 均为 507 成功、5 个撤销期失败、0 未完成；每轮 revoke/drain/install 和结束点的 live、pending、miss、fence、DMA、CQ、Read credit 均为 0。
- 撤销期 NAK 返回非致命错误 CQE，不重置 QP，后续 WR 在新授权下继续。
- poll ioctl 没有独立硬件 Timing 延迟参数，但 guest ioctl 与 `write_cmd()` 等待指令会消耗 gem5 时间。
- 证据：`results/auth/phase-a-stress-dynamic-read-512-resources.log`、`results/auth/phase-a-stress-dynamic-write-512-resources.log`。

## 阶段 B：真实对象寻址（部分完成，当前暂停）

已冻结的真实布局与映射：

- 8 个独立 2 MiB 原生 MR，每 MR 32 个不重叠的 64 KiB 对象，共 256 个对象、16 MiB 数据区。
- 旧 4 KiB `shared_alias` 实现与测试保留，只用于共享物理区独立授权，不用于本布局的覆盖声明。
- 目标只根据真实报文 `(rkey, vaddr, len)`、MPT 和受保护配置选择对象，不接收测试 object id。
- 在 MPT 后按 `(rkey, PD)` 找 MR 槽组，以 `offset >> 16` 直接索引 64 KiB 对象，再检查范围和 grant；同 MR 跨界拒绝。
- 直接对象索引固定计 1 个 RNIC clock cycle；MPT/MTT、grant 元数据、目录和 DMA 分开建模，后续 F/S/SC 必须一致。

已通过：

- U01：86/87/83 次，合计 256 次，全部成功，256 对象和 8 个 guard 校验为 0 错误。
- U04：2048 次覆盖预热（666/691/691），随后 4096 次测量（1382/1383/1331），全部成功且校验为 0 错误。
- H04：2048 次覆盖预热，随后 8192 次测量（2765/2765/2662），全部成功且校验为 0 错误。
- 预热不计入测量窗口；测量集合分别统计主体、对象、grant 和分布。
- 80 个主体、256 个 `native_segment` 对象、3072 条授权由真实 probe 生成，并经 C++ 与 Python 独立解析。
- 阶段 A 的 512 次 Read/Write、24 组组件容量、功能语义、Timing、集成、保护、QP、IPv6、故障和默认冒烟均已复验。

当前未解决，不能宣称阶段 B 全部完成：

- mode=103 的 Write 负例仍有 165 个对象显示初始模式。源 payload、raddr、mrStart 和 mttIdx 已证实正确，目标授权 live=0；Write 实际落盘问题仍在定位。
- 同 MR 跨界 80 次设备拒绝已观察到，但 Write 数据校验未通过，不能把该负例标为通过。
- `mw-timing` 独立回归超过 20 分钟无新日志，已停止并保留为未解决项。
- 干净恢复、最终 patch/checksum 更新和最终验收尚未完成。

## 关键文件

- 对象与授权模型：`model/csrna/src/dev/rdma/auth_types.hh`、`auth_store.hh/.cc`。
- Timing F：`auth_engine.hh/.cc`、`auth_metadata.hh/.cc`。
- RNIC 最终准入、同步拒绝、CQ/DMA/Read 账本：`model/csrna/src/dev/rdma/hangu_rnic.cc`、`hangu_rnic.hh`。
- KFD poll 与 ICM 映射：`model/csrna/src/dev/rdma/hangu_driver.cc`、`kfd_ioctl.h`。
- guest poll/MR/矩阵：`model/csrna/tests/test-progs/hangu-rnic/src/libhgrnic.c`、`librdma.c`、`librdma.h`、`server.c`、`client.c`。
- 配置生成与独立检查：`analysis/auth_full_config.py`、`analysis/auth_oracle.py`、`analysis/check_auth_matrix.py`、`analysis/check_phase_a.py`。
- 统一入口：`scripts/run_auth.sh probe`、`scripts/run_auth.sh matrix`、`scripts/run_auth.sh capacity`。
- 设计与验收：`docs/auth_design.md`、`docs/auth_acceptance.md`。

## 后续顺序

1. 先解决 mode=103 Write 落盘与 80 次跨界的联合验收，再讨论性能扩展。
2. 单独定位 `mw-timing` 无进展问题，不把它混入授权通过结论。
3. 完成后重跑 `probe`、`matrix`、512 动态和全量回归，再执行干净恢复、patch/checksum 更新。

新聊天先阅读本文件、`docs/auth_design.md` 和 `docs/auth_acceptance.md`。不要清理当前有意源码修改和未跟踪交付头文件。
