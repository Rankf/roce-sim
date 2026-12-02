# Agent 授权功能语义与 RNIC 接入设计

## 当前定位

本文对应 G1 功能实现和 G2 第一阶段的 Timing F 接入。当前不包含完整容量曲线、S/SC 或全部 A01—A12 验收结论。

新增模块默认关闭。`enable_auth=false` 时不创建授权存储、操作上下文或授权判断分支。

## 逻辑类型

`auth_types.hh` 定义：

- 主体实例：租户、主体和 incarnation；
- 对象实例：对象和 generation；
- QP 会话键：本地 QPN、对端 QPN、QP generation 和源节点 `peerNode`；
- 原生映射：key、PD、基址、长度和映射 incarnation；
- 不可变权限描述：精确 offset、length、operations 区间；
- 授权实例：holder、object、descriptor、parent 和 delegable；
- 逻辑操作：完整地址、长度、操作类型、依赖快照和生命周期状态。

区间采用半开语义。长度为零、地址下溢、末尾越界和跨描述空洞均拒绝。一次操作必须由一条授权的一个区间完整覆盖，不能拼接多个区间或多个授权。

## 管理面语义

`Auth::Store` 提供：

- `bindSubject`：绑定受保护 QP 会话和主体实例；
- `registerObject`：登记对象及原生映射，拒绝未声明的重叠对象；显式 `shared_alias` 允许多个逻辑对象共享完全相同的 key/PD/基址/长度/incarnation；
- `registerDescriptor`：安装不可变描述；
- `createGrant`：创建根授权或从当前父实例派生；
- `revokeGrant`：停止对应授权的新准入；
- `drainComplete`：确认相关已准入操作全部结束；
- `resetSession/resetLocalQpn`：清除会话绑定，保留已准入快照的清理路径。

子授权必须保持相同对象实例，描述不得超出父授权，父授权必须可继续委托。每个主体实例和对象实例组合最多一条活跃授权。重新授权使用新 grant id/incarnation，不能原地修改旧授权。

共享别名不是独立原生 MR，也不会给报文增加逻辑对象 ID。最终准入遍历同一原生映射的对象实例，选择当前主体具有活跃授权的对象；其他主体的授权不能借用。撤销某个对象的授权不影响同组其他对象，退休单个别名只移除该实例，最后一个实例退休才删除原生索引。由于报文无法指定同主体下的某个别名，完整 RNIC 场景只能证明配置规模及实际选中的授权，不能把请求数等同于所有逻辑对象均被独立寻址。

## 准入与 Drain

`beginOperation` 记录逻辑操作和当前会话主体。`admit` 按以下顺序检查：

1. 操作非零长度且处于 Pending；
2. 当前 QP 会话绑定仍与主体一致；
3. 原生生命周期守卫有效；
4. 原生 key/PD/基址/长度对应已登记对象；
5. 完整操作位于对象范围内；
6. 唯一活跃授权及全部父实例当前有效；
7. 一个描述区间完整覆盖操作和权限。

成功后才进入 Admitted。后续 DMA 分包调用 `authorizeChunk`，只检查分包没有扩大原逻辑操作，不重新把旧快照当成当前授权。

撤销后，Pending 或新操作不能使用旧授权；已 Admitted 操作可以完成。`drainComplete` 要求授权已撤销且没有处于 Admitted 的依赖操作。操作完成具有幂等清理语义，不能把单个 Write 包完成误认为整个逻辑 Write 完成。

## RNIC 接入

### 配置

SimObject 参数：

- `enable_auth`：默认 `False`；
- `enable_auth_timing`：默认 `False`，启用 F 的 Timing 引擎；
- `auth_config`：受保护管理面配置文件；
- `auth_metadata_base`：模拟内存中的授权元数据基址，默认 `0x8000000`。

命令行对应 `--rnic-enable-auth`、`--rnic-enable-auth-timing`、`--rnic-auth-config` 和 `--rnic-auth-metadata-base`。开启授权但未提供配置，或配置解析失败时终止启动。

### 操作创建

- `wrRpuProcessing()` 在 Write 首包按 RETH 完整地址和总长度创建操作，后续包通过 `remoteWriteAuth` 共享；
- `rdRpuProcessing()` 按 Read Request 完整地址和长度创建操作；
- `MrReqRsp::authOperation` 通过 `DmaReq::owner` 保持生命周期，不修改报文或描述符格式。

### 最终门控

`MrRescModule::mptRspProcessing()` 先执行既有 `isMRMatching()`。成功后，在 MTT 请求之前调用 `authorizeRequest()`：

- 非授权模式、非远端 Read/Write 和非目标数据通道直接沿用原路径；
- 缺失操作上下文拒绝；
- `Auth::Store::admit` 和当前分包范围检查全部通过才进入 MTT；
- 拒绝进入既有 `protectionErrorProcessing()`，复用 NAK/CQE、Read credit 和 MW 释放。

完成路径根据 Read 全部 DMA 或 Write Last/Only 包释放逻辑操作。QP Reset 清除本地 QPN 的会话绑定和待准入操作，已准入上下文仍由实际 DMA/错误回调清理。

## 配置文件

当前使用文本管理配置：

```text
session <local_qpn> <peer_qpn> <qp_generation> [peer_node] <tenant> <subject> <incarnation>
object <object_id> <generation> <native_key> <pd> <base> <length> <native_incarnation> [shared_alias|native_segment]
descriptor <descriptor_id> <r|w|rw> <offset> <length> [...]
grant <id> <incarnation> <tenant> <subject> <subject_incarnation> <object> <object_generation> <descriptor> <parent> <parent_incarnation> <delegable>
```

数字支持十进制和 `0x` 十六进制。`#` 后为注释。`peer_node` 可省略，单节点默认为 0；多发送端使用报文源 MAC，防止不同发送端复用同一主体身份。该文件代表受保护管理输入，不是不可信报文输入。

## 独立检查

- `tests/auth_semantics_test.cc`：C++ 语义、边界、父依赖、撤销、Drain、Reset 和多包生命周期测试；
- `tests/auth_engine_test.cc`：F 的 miss/hit、重试、容量、撤销、Drain 和 Reset 测试；
- `analysis/auth_oracle.py`：独立 Python 配置解析和语义判断；
- `analysis/auth_layout.py`：按显式位宽计算 packed SRAM/片外字节；
- `analysis/check_auth_integration.py`：端到端允许/拒绝、完成数、guard 和数据效果检查；
- `scripts/run_auth.sh`：统一功能检查入口。

## G2 第一阶段 Timing F

`Auth::Engine` 在可选 Timing 模式下实现：

- 128 组×4 路快表，采用无效项优先、近似 LRU 替换；
- 4 个当前状态目录 bank，每 bank 一读一写、读延迟 2 cycle，目录写与读取保持顺序；
- 最多 64 个待准入候选、32 个 miss 和 8 个更新栅栏；
- 固定 512 B 元数据槽，启动时通过 `PhysicalMemory::functionalAccess` 初始化；
- miss 通过现有 `DmaReq` 和 `DmaEngine` 发起真实 Timing 读取，响应到达后才解码授权描述；
- 命中只复用不可变描述，最终仍复核原生守卫、当前授权及父实例、完整范围和更新栅栏；
- 队列满时施加背压，RNIC 保留请求并在后续周期重试；
- 撤销先安装栅栏并逐候选扫描，再提交 `CommitRevoke`，Drain 另行等待依赖操作结束；
- `installGrant` 安装新实例元数据，`retireObject` 要求相关授权全部撤销并 Drain 后才允许对象复用。

`AUTH_METADATA_ISSUE` 和 `AUTH_METADATA_RESPONSE` 用于证明查询经过真实元数据通道。同步功能模式仍保留，用于独立语义参考。

## 真实 MR 分段寻址与固定开销

完整 RNIC 使用 8 个独立 2 MiB 原生 MR，每个 MR 划分 32 个不重叠的 64 KiB `native_segment` 对象，共 256 个对象和 16 MiB 数据区。`shared_alias` 仍只用于表示完全相同物理区的独立授权，不用于这些分段对象。

原生 MPT 查询取得真实 `(rkey, PD, MR base, MR length)` 后，授权层按 `(rkey, PD)` 找到分段槽组，以报文 `vaddr` 相对 MR 基址的 `offset >> 16` 直接选择对象，再检查完整 `(vaddr, len)` 是否落在该对象内以及当前主体 grant。跨相邻对象的请求不能进入下一槽位，不使用测试程序注入的 object id。

该直接对象索引固定计 1 个 RNIC clock cycle，包含在候选完成调度中；原生 MPT/MTT、授权元数据读取、目录读取和 DMA 延迟分别计算。后续 F/S/SC 必须保持这一对象寻址和开销口径，不能通过线性扫描对象或省略对象索引改变对比条件。

## 完整 RNIC 多主体场景与管理轨迹

`auth-matrix` 使用三个发送 RNIC（27/27/26 个独立 QP）和一个目标 RNIC（80 个 QP），保持 `local_qpn + peer_qpn + qp_generation + peerNode` 会话唯一。`peerNode` 使用报文源 MAC，避免不同发送端复用相同 QPN 时发生主体混淆。

- U01：三端合计 256 次请求；
- U04：三端合计 1024 次请求；
- H04：三端合计 2048 次请求。

额外请求只分配给第一个发送端的前 16 个 QP，避免三端重复加码。`CQ_CAPACITY=1024` 仅用于避免共享 CQ 成为无关瓶颈。

完整配置由 `analysis/auth_full_config.py` 从真实探测日志生成：80 个主体、256 个显式共享对象、3072 条授权。当前稳定原生路径只有一个 4096 B 单页 MR，因此这些对象是该原生页的授权别名，不是 256 个独立 64 KiB MR。每个主体在同一原生映射下命中其首个可用对象授权，三组完整 RNIC 场景实际选择 80 条主体授权、8 个逻辑对象；组件容量实验才覆盖 256 个独立对象关系。检查器分别核对配置规模、请求完成数、元数据授权数和实际对象数，不将二者混称。

`auth_trace` 支持 `revoke <tick> <grant> <incarnation>`、`drain <tick> <grant> <incarnation>` 和 `install <tick> <base_grant> <new_grant> <new_incarnation>`，通过定时事件执行撤销、排空确认和新实例安装，记录 `AUTH_MANAGEMENT`。动态场景包含旧授权成功、撤销期预期拒绝和 Drain 后新授权恢复；Drain 必须先于安装，且不能有过长撤销窗口耗尽原生 Read credit。

## 组件容量负载

`tests/auth_capacity_test.cc` 使用 8 租户、80 个独立发起主体、256 个对象和 3072 条授权，复用同一 F 引擎和真实 Timing 元数据路径：

- 工作集为 256/512/1024/2048 条活跃授权关系，按对象嵌套；
- 均匀模式从对象和对应活跃子代理选择，热点模式固定 80 个热点授权对并设置 90% 热点分支；
- U01 分别校准均匀和热点参考率，后续配置使用各自 50% 注入率；
- 预热 16384、测量 131072，种子为 11/23/47；
- 背压重试不改变计划提交时间，最终必须排空。

`--quick` 只用于开发检查，不能替代正式样本量。

## 当前边界

- 功能模式为同步判断；Timing 模式已接入初版 F，但尚无完整性能与容量结论。
- RNIC 适配层的原生 mapping incarnation 暂时使用同步有效守卫；异步元数据返回时的持久实例复核仍需后续完善。
- Atomic、SEND/RECV 不自动套用 Read/Write 授权。
- 尚未实现定时管理更新 trace、80 QP 完整 RNIC 容量实验和 S/SC。
- 尚未实现标准 verbs 接入、报文身份认证、任意网络重放防护或真实硬件证明。
