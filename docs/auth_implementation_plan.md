# RoCEv2 多租户 Agent 授权仿真实施计划 V0.1

## 1. 目的与实施结论

本文把 `RoCEv2_多租户Agent共享内存权限隔离_实验与实现方案_V0.1.docx` 转换为可执行的工程计划。

当前资料足够开始 G0、G1 和 G2，但不适合一次性实现全部 F/S/SC 和全部实验轴。推荐先完成一个可验证的纵向切片：

> 受保护 QP 会话绑定 → 管理面创建主体、对象和授权 → RC Read/Write 逻辑操作授权 → 原生 MR/MW 检查 → DMA 前最终准入 → 撤销与 Drain → Timing F 基线。

F 的语义、时序、资源和撤销闭环稳定后，才能用相同预算和 trace 比较 S、SC 与 U。不能先写压缩结构，再反推安全语义。

本计划不改变当前已经通过的 RoCEv2、PFC、RX、MS 和 BR 验收结论。授权功能默认关闭，新增证据单独登记。

## 2. 已核对的工程基线

- 工作目录：`/mnt/volume4/roce_sim`。
- 上游提交：`5270d51c584055fb21f05602d624c2bcfb4184c7`。
- 当前完整补丁：`patches/csrna-rocev2-protection.patch`。
- 当前回归二进制：`model/csrna/build/X86/gem5.opt`。
- 构建环境：GCC/G++ 9.4.0、Python 3.8、SCons 3.1.2，使用项目内隔离环境。
- 当前源码中的修改和未跟踪头文件均是有意交付内容，禁止通过 reset、clean 或旧快照恢复来清除。
- 完整旧结果目录已经清理，性能实验必须生成新的 manifest、trace、事件和统计，不能把历史摘要当作新实验输入。

已核对的文档偏差：

- 方案提到的 `docs/model_capability_review.md` 当前不存在，G0 需要补充真实接入审查，不能假设该文档已经提供结论。
- 部分文档提到的 `scripts/setup.sh` 当前不存在；实际构建入口为 `scripts/bootstrap.sh` 和 `scripts/build_model.sh`。G0 应统一文档与真实构建入口。
- 本文列出的授权文件、配置和命令均是待新增内容，不是对当前工程已有能力的声明。

## 3. 真实源码接入点

### 3.1 RC 请求与逻辑操作形成

- `RdmaEngine::rpuProcessing()`：取得目标 QPC、检查请求类型和 PSN，并分派 Read/Write。位置：`model/csrna/src/dev/rdma/hangu_rnic.cc:3406`。
- `RdmaEngine::wrRpuProcessing()`：Write 首包包含完整 RETH 地址和总长度，后续包使用 `remoteWriteAddr/Remaining/Key`。位置：`hangu_rnic.cc:3150`。
- `RdmaEngine::rdRpuProcessing()`：一个 Read Request 中包含完整远端地址和长度，并创建目标 Read DMA 请求。位置：`hangu_rnic.cc:3256`。

因此，Write 授权必须在首包按完整逻辑操作建立上下文，后续包引用同一上下文；不能只对当前包长度独立授权。Read 可在请求入口建立单个逻辑操作上下文。

### 3.2 原生保护与最终 DMA 门控

- `MrRescModule::transReqProcessing()`：取出数据请求、解析 MW，并启动 MPT 查询。位置：`hangu_rnic.cc:4541`。
- `MrRescModule::isMRMatching()`：检查 key、MR 有效状态、PD、范围、权限和 MW，并取得 MW 引用。位置：`hangu_rnic.cc:4046`。
- `MrRescModule::mptRspProcessing()`：原生检查成功后设置 MTT 信息并调用 `mttReqProcess()`。位置：`hangu_rnic.cc:4448`。
- `MrRescModule::mttRspProcessing()`：取得物理映射后调用 `dmaReqProcess()`。位置：`hangu_rnic.cc:4516`。
- `MrRescModule::dmaReqProcess()`：真正向 DMA 队列提交受保护数据读写。位置：`hangu_rnic.cc:4165`。

首选最终门控位置是 `mptRspProcessing()` 的原生检查成功之后、`mttReqProcess()` 之前。该位置可以同时保证：

1. 原生保护拒绝时，新增授权不能补救；
2. 新增授权拒绝时，不进入 MTT 和 payload DMA；
3. 原生检查已取得的 MW 引用可沿既有 `protectionErrorProcessing()` 释放，避免授权拒绝造成引用泄漏。

不能只把授权检查放在 `wrRpuProcessing()` 或 `rdRpuProcessing()` 入口，因为入口检查后 MR/MW/QP 生命周期仍可能变化，最终准入前必须重新验证原生生命周期守卫。

### 3.3 生命周期与回调

- `MrReqRsp` 已保存 QPC、QP generation、请求/响应报文、MW 和分块状态，可增加内部授权上下文引用，不应修改线上描述符布局。位置：`hangu_rnic_defs.hh:402`。
- `DmaReq::owner` 保持 `MrReqRsp` 生命周期，可间接保持授权操作上下文。位置：`hangu_rnic_defs.hh:568`。
- `protectionErrorProcessing()` 负责既有错误 NAK/CQE、Read credit 和 MW 释放。位置：`hangu_rnic.cc:1471`。
- `dmaWriteDoneProcessing()`、`dmaRrspProcessing()` 和 `finishReceive()` 是 Drain、真实 DMA 效果和引用释放的重要接入点。

### 3.4 参数与构建

- `src/dev/rdma/Rnic.py`：新增授权开关和资源参数的 SimObject 接口。
- `src/dev/rdma/SConscript`：登记新增源码和 DebugFlag。
- `configs/example/rdma/hangu_rnic_se.py`：把命令行配置传入 RNIC，并写入配置/统计证据。
- `scripts/build_model.sh`：沿用现有完整构建，不另建不兼容工具链。

## 4. 首版范围与边界

### 4.1 首版纳入

- 目标 RNIC 的 RC Read/Write 远端对象访问。
- 单包、多包、跨页和真实 Timing DMA。
- 主体实例、对象实例、授权实例和父依赖。
- 精确半开字节区间、Read/Write 操作位和完整范围覆盖。
- 派生、撤销、重新授权、Drain、Reset 和晚到回调。
- F 平面基线、有限缓存/队列/端口和局部更新栅栏。
- 组件回放与完整四 RNIC 代表验证。

### 4.2 首版不自动扩展

- Atomic、SEND/RECV 的相同授权语义；这些操作只回归，不默认套用 Write 规则。
- 标准 verbs/uverbs 软件接入。
- 报文自报主体字段、逐包密码学认证和任意网络重放防护。
- 恶意宿主、同一进程任意原生代码互攻击。
- 超过当前四 RNIC/双交换机基线的任意拓扑。
- 商用 RNIC 频率、真实设备安全性和工业工作负载收益声明。

## 5. 模块划分

### 5.1 `auth_types.hh`

定义不依赖缓存实现的逻辑类型：

- `SubjectInstance`：租户、主体和 incarnation。
- `ObjectInstance`：对象、generation、原生映射实例和字节范围。
- `GrantInstance`：holder、object、parent、grant incarnation、delegable 和状态引用。
- `PermissionDescriptor`：一个或多个精确 offset/length/operations 区间，不可变。
- `NativeGuard`：QP/MR/MW 生命周期及原生映射实例。
- `AuthOperation`：逻辑操作、完整范围、依赖向量、准入快照和引用状态。
- `AuthDecision`：Allow/Deny、原因和最终准入序号。

主体、对象和授权实例必须使用独立身份，不用地址、缓存指针或普通报文字段代替 incarnation。

### 5.2 `auth_store.*`

负责：

- 受保护 QP 会话到主体实例的绑定；
- 对象和原生映射实例登记；
- create/derive/revoke/drain/reset 管理操作；
- 不可变描述、授权记录和当前状态目录；
- 父实例替换后旧子授权保持失效；
- generation 不回退和资源退休；
- 输出字段位宽、对齐、槽数和 SRAM 布局。

QP 绑定至少考虑目标 RNIC、目标/对端 QPN 和 QP generation。不能把 QPN 或 rkey 单独当作强身份。

### 5.3 `auth_engine.*`

负责：

- `trySubmit`：有限待准入队列和背压；
- F 权限快表、miss 队列和元数据请求；
- 父链读取、完整范围比较和最终准入仲裁；
- 更新栅栏、候选登记和重检；
- `CommitRevoke`、`DrainComplete` 和 Reset；
- `onDmaDone` 的真实效果与引用计账；
- 事件、资源和延迟统计。

功能参考模式可以同步求值，但必须与 Timing 模式明确分开。Timing 模式不得从功能参考表直接取结果并跳过元数据响应。

### 5.4 `auth_oracle.py`

独立实现精确语义，不调用 C++ 候选的缓存、压缩或命中判断：

- 检查主体、对象、父依赖和完整区间；
- 重放管理轨迹并计算预期状态；
- 按实际 Admit/CommitRevoke 顺序判断动态竞态；
- 检查目标内存、返回字节、DMA 区间和引用事件；
- 输出不一致的请求、事件和实例，而不是只比较 CQE。

## 6. 分阶段实施

### G0：冻结接入设计与资源清单

工作内容：

1. 核对当前源码、补丁反向应用、二进制和保留校验。
2. 保存当前 `git status` 和构建配置，确认不覆盖有意修改。
3. 补充真实接入审查，修正不存在的文档和构建入口说明。
4. 冻结主体绑定键、对象与原生映射实例表示、操作上下文生命周期。
5. 冻结 F 的 packed 布局、索引函数、bank 映射、队列和事件优先级。
6. 定义 manifest、trace、requests/events/resources/summary 的 schema。

完成条件：

- 明确 Read/Write 从请求入口到最终 DMA 的调用链和所有权。
- 明确授权拒绝后的 NAK/CQE、Read credit、MW 引用和 RX lease 处理。
- 资源布局可由脚本生成并核对总字节，不使用 `sizeof(C++容器)` 估算硬件成本。
- 默认关闭授权时不改变任何现有行为。

### G1：功能语义与最小端到端闭环

工作内容：

1. 实现逻辑类型、管理面、独立参考检查器和基础配置解析。
2. 实现主体绑定、对象实例、精确范围、操作位和最多四级父依赖。
3. 实现 create/derive/revoke/drain/reset 的功能语义。
4. 在 Write 首包和 Read 请求入口创建逻辑操作上下文。
5. 在原生 MPT 检查成功后接入同步功能门控；后续分块保持同一授权快照。
6. 接通授权拒绝、Read credit、MW 引用、多包结束和 Reset 清理。
7. 先覆盖单包 Read/Write，再覆盖多包、跨页和重复请求。

完成条件：

- A01—A04 以及 A07—A11 的功能语义路径通过。
- 原生允许而授权拒绝、授权允许而原生拒绝均正确。
- 拒绝路径没有受保护 payload DMA、错误数据返回或引用泄漏。
- 多包后续包不能扩大首包范围，重复请求不能重复产生数据效果。
- 默认关闭授权时，Read/Write Timing 冒烟和保护回归保持。
- 此阶段只声明功能正确，不声明性能或固定周期吞吐。

### G2：F 的 Timing 基线与容量实验

工作内容：

1. 实现 128 组×4 路 F 快表和精确 tag/范围比较。
2. 实现 8192×16 B 当前状态目录、4 bank、每 bank 1 读 1 写和 2 cycle 读延迟。
3. 实现 64 待准入、32 miss、256 在途操作、32 管理命令和 8 栅栏槽。
4. 元数据缺失通过真实 Timing 内存请求、响应、retry 和有限队列推进。
5. 实现候选登记、局部栅栏、最终准入复核和每周期有限扫描。
6. 分离 Admit、CommitRevoke、DrainComplete 和真实 DMA 完成。
7. 完成组件回放、校准和完整 RNIC 接入。

完成条件：

- A01—A12 全部通过，越权效果、陈旧复活和重复释放为 0。
- 所有队列有容量、服务规则和超限行为，最终请求去向完整。
- 完成八组配置×三种子的 F 组件实验。
- 完整 RNIC 先完成 U01、U04、H04，再决定是否补全八组。
- 曲线能由 miss、端口等待、元数据流量、队列或外部瓶颈解释。
- 如果 F 没有形成真实缓存压力，先检查负载和统计，不删除合理缓存制造曲线。

### G3：S 与 SC 同预算比较

前置条件：F 的安全测试、资源账本和容量曲线已经可信。

- 先实现 S：不可变描述去重，授权实例和撤销状态保持独立。
- 再实现 SC：紧凑主体绑定缓存与共享规则缓存分离。
- 所有新增索引、解码和第二级缓存从同一 SRAM 总预算扣除。
- 重放八组配置及高/低共享实验，记录额外查询和冷 miss 成本。
- A01—A12 对每个被报告方案重新通过。

允许得到负结果。片外表变小不能自动推出快表容量或吞吐提高。

### G4：扩展实验轴与 U 消融

按单一变量依次进行：

- 共享程度；
- 主体数量和吞吐压力；
- 层次深度；
- 动态授权和父/叶撤销；
- 更新扇出与无关请求影响；
- 粒度、空洞、非对齐和消息大小；
- 混合租户干扰和配额代价。

U 只改变更新组织，不与 S/SC 的表示变化混入同一消融。

### G5：完整验收与交付

- 默认关闭授权执行受影响的既有回归。
- 覆盖 RC、保护、QP/MW、DMA、双栈及必要的 PFC/RX/MS/BR 代表场景。
- 从当前完整源码补丁重新构建，运行至少一个授权压力场景。
- 更新完整补丁、脚本、检查器、文档和 `env/checksums.sha256`。
- 确保补丁包含新增及未跟踪交付文件，不能只依赖默认 `git diff`。
- 保存 manifest、trace 摘要、配置/统计、事件、pcap、检查日志和结果对应关系。

## 7. 建议文件清单

新增：

- `model/csrna/src/dev/rdma/auth_types.hh`
- `model/csrna/src/dev/rdma/auth_store.hh`
- `model/csrna/src/dev/rdma/auth_store.cc`
- `model/csrna/src/dev/rdma/auth_engine.hh`
- `model/csrna/src/dev/rdma/auth_engine.cc`
- `configs/auth/`：资源配置、管理轨迹和容量负载。
- `tests/auth/`：语义、边界、撤销和资源耗尽测试。
- `analysis/auth_oracle.py`
- `analysis/check_auth.py`
- `scripts/run_auth.sh`
- `docs/auth_design.md`
- `docs/auth_acceptance.md`

预计修改：

- `model/csrna/src/dev/rdma/hangu_rnic_defs.hh`
- `model/csrna/src/dev/rdma/hangu_rnic.hh`
- `model/csrna/src/dev/rdma/hangu_rnic.cc`
- `model/csrna/src/dev/rdma/Rnic.py`
- `model/csrna/src/dev/rdma/SConscript`
- `model/csrna/configs/example/rdma/hangu_rnic_se.py`
- 必要的测试程序、构建/运行脚本和环境文档。

不把授权自报字段加入 BTH/RETH、TxDesc/RxDesc/CqDesc 或 QPC 的线上保留区。内部 `MrReqRsp` 可以持有授权上下文智能指针，但要避免形成循环引用。

## 8. 配置、日志与结果

### 8.1 配置要求

`run_auth.sh check-config` 必须在启动仿真前检查：

- 方案、模式、拓扑和 trace 是否匹配；
- 总 SRAM 是否等于各 packed 类之和；
- cache set 数、way 数、slot 字节和索引是否合法；
- bank、端口、队列和最大依赖深度是否完整；
- 工作集是否嵌套，热点对是否固定，种子是否一致；
- 注入率是否来自冻结的校准 manifest；
- 所有必需路径和参数是否存在。

缺少参数时终止，不补造默认值。

### 8.2 事件与资源

每次逻辑操作至少记录：

- planned_submit、actual_enqueue、native_ready、auth_enqueue；
- metadata_issue/response、候选登记、重检和最终仲裁；
- Admit、payload_DMA_begin/end、completion；
- CommitRevoke、DrainComplete、Reset 和引用释放。

资源日志至少区分：

- 快表、目录、描述索引、miss、待准入、在途操作和栅栏字节；
- hit/miss、替换、失效项占用和 metadata B/op；
- bank 等待、端口冲突、队列峰值和背压；
- 更新阻塞、无关请求重检和 Drain 等待。

### 8.3 结果目录

建议：`results/auth/<variant>/<case>/<seed>/`。

历史清理后的其他阶段结果目录不得当作现成输入。未实际运行的配置标记“未执行”，不能写成 PASS。

## 9. 验证策略

### 9.1 每次功能修改

- 对应 `tests/auth/` 和独立 oracle。
- 默认关闭授权的 Read/Write Timing 冒烟。
- 受影响的保护、QP/MW、DMA 或多包测试。
- 拒绝场景同时检查 guard、目标内存和引用，不只看错误 CQE。

### 9.2 阶段冻结前

使用项目真实入口：

```bash
JOBS=16 ./scripts/build_model.sh
./scripts/run_smoke.sh
python3 analysis/check_timing_rc.py results/rc-smoke-*-write results/rc-smoke-*-read
```

按影响范围运行保护、QP、MW、RC state、IPv6、交换、PFC/RX/MS/BR，不要求每次小编辑都执行全部长回归。

### 9.3 性能证据

- 先在 U01 校准组件和完整 RNIC 参考率，再冻结为各自 50%。
- 组件与完整 RNIC 的绝对吞吐不跨模式直接比较。
- 三种子分别报告，预热 16384、测量 131072，停止注入后排空。
- 排队和入口等待必须计入延迟；过载结果不能伪装成稳态 p99。
- goodput、成功授权操作/s、拒绝请求和重传字节分开统计。

## 10. 关键风险与处理决定

### 10.1 可信主体绑定

风险：只按 QPN 或报文字段绑定会允许主体冒用。

处理：使用受保护管理面建立 RNIC＋QP 会话＋generation 到主体实例的映射；普通请求不能修改绑定。

### 10.2 原生映射实例不足

风险：当前 MR valid/key 和 MW 状态不能直接表达所有重新注册与复用实例。

处理：在授权管理面维护独立 native mapping incarnation，并在最终准入复核；不能把缓存指针当作持久身份。

### 10.3 多包和异步检查竞争

风险：首包授权后后续包提前进入，或原生生命周期在等待期间改变。

处理：首包创建完整操作上下文；后续包保存引用并等待同一决策；最终 DMA 前复核 native guard、授权状态和更新栅栏。

### 10.4 撤销最后准入竞态

风险：候选已读旧状态，在栅栏移除后仍使用旧结果。

处理：候选先登记完整依赖，再读当前状态；扫描和重检标记保持到最终仲裁之后；同 tick 使用固定优先级和日志。

### 10.5 资源与 80 QP 上限

风险：现有 QPC cache、Read credit、CqDesc 或软件队列不足以支撑 80 个独立主体。

处理：先执行资源预检；需要时扩展模型并计入成本，不能合并不可信主体或减少 QP 后仍声称 80 主体。

### 10.6 永久阻塞

风险：PFC 永久暂停或内存不响应会使 Drain 永不完成。

处理：报告未排空和无进展，不用定时器伪造 DrainComplete。

## 11. 第一批实际开发任务

建议下一步只启动以下批次：

1. 完成 G0 基线校验、调用链审查和 packed 布局 schema。
2. 新增 `auth_types.hh`、独立 `auth_oracle.py` 和第一批语义测试。
3. 实现管理面主体/对象/授权实例及 create/derive/revoke/drain/reset。
4. 实现单包 Read/Write 的默认关闭功能门控，再扩展多包上下文。
5. 通过 A01—A04 和基础撤销/Reset 测试后，再进入 F Timing 缓存。

第一批不实现 S/SC，不运行大规模容量实验，也不提前宣称压缩收益。

## 12. 最终完成判据

只有同时满足以下条件，才能声明对应阶段完成：

- 安全：A01—A12 按阶段通过，越权效果和陈旧授权复活为 0。
- 生命周期：无重复释放、旧回调污染或未说明的资源泄漏。
- 资源：所有表、缓存和队列有容量、字节和超限行为。
- 时序：元数据进度由真实 Timing 响应和有限服务规则推进。
- 实验：相同预算、相同 trace、完整请求去向和可解释结果。
- 回归：默认关闭授权时冻结基线保持，相关既有回归通过。
- 交付：源码、补丁、二进制、配置、trace、结果和校验可一一对应。

科研判断不以“实现完成”代替“命题成立”。如果 S/SC 无收益，保留负结果；如果端到端瓶颈不在授权模块，只报告组件级有限结论。
