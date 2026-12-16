# Compass Brief：当前接入、Extension 收拢与无侵入演进报告

更新：2026-11-20（America/Toronto）。[返回导航](../README.md) · [验证与证据](../validation/invasiveness.md) · [时序图源文件](../diagrams/main-session.drawio)

本文回答四个问题：当前 Brief 如何运行、为什么需要修改宿主；最新 Extension 能接住哪些职责；保留现有功能时如何收拢接入、还剩哪些侵入；要独立安装且不修改宿主源码，还需要什么接口。**本文是分析和设计建议，没有实施重构，也没有批准删掉现有门禁、预算或提交检查。**

**结论：只支持自动注册 middleware，还不足以让当前 Compass 完全无侵入。** 它能消除部分挂载代码，但当前 Compass 同时依赖 Agent 构建、模型请求上下文、工具执行事实、维护模型、会话状态和主执行完成策略。最新 Extension 已覆盖工具、配置入口、每轮上下文和工具前后钩子，还提供会话专属目录；缺口集中在有状态运行实例、每次模型请求的动态投递与确认、完整执行事实、宿主协调的状态保存及收尾。

## 1. 范围、基线与“侵入”的含义

### 1.1 本报告对照的是哪些版本

| 对象 | 已核实版本 | 用途 |
| --- | --- | --- |
| 当前工作分支 | `codex/compass-modular-latest-20261119`，`b8e6ad2eec171ac9748791560aba3b8384ac6d20` | 描述正在运行的 Compass 接入 |
| 分支原始基线 | `9228ec4af94bd6723ef9fb53503c1ea655fb4016` | 计算 Compass 引入的源码改动，避免混入后续上游变化 |
| 最新 `origin/main` | `90a3fb99c4d4ab476bdaf595bdace183e54dd7df`，2026-11-20，`!218 merge github-pr-316 into main` | 评估现在可用的 Extension 能力 |
| CodeHelix 冻结来源 | `8bd4d56dadbdac90cf6a814fecec528576968371` 中的 R5 归档 | 理解历史实验策略和业务来源，不当作当前宿主 API |

已 fetch 并读取最新 main，没有 checkout、pull 合并或改动生产代码。最新 main 相对原始基线新增 5 个提交；本报告涉及的 Extension、工具装配、中间件、engine、状态 serializer、子代理和 workflow 构建代码没有变化。因此下文讲的是**最新 main 已经具备的能力**，不是把这些能力误称为本次同步才新增。

背景材料为[目标维护 HTML](</Users/yiikou/WorkSpace/obs_second_brain/02_Staging/compass进展202611/目标维护 - compass-report-v10-full.html>)，只作为背景内容。CodeHelix 的[业务设计](https://github.com/yiikou/CodeHelix-Plugin/blob/8bd4d56dadbdac90cf6a814fecec528576968371/plugins/compass-brief/docs/runtime-design.md)和[冻结实验说明](https://github.com/yiikou/CodeHelix-Plugin/blob/8bd4d56dadbdac90cf6a814fecec528576968371/plugins/compass-brief/analysis/failure-cases/r5-four-batch-reproduction-20261023/README.md)来自本地 Git 对象核对。旧 `FeatureDefinition / chrys.features` 接口不在当前宿主中，不能直接搬回作为解决方案。

### 1.2 Brief 与执行策略是两类职责

**Brief 业务**保存任务目标、要求和约束（G/R/K），将实际执行形成的 Evidence 与模型提出的 Claims 分开，经规则校验、维护后生成包含缺口、冲突和可回查引用的 Brief，供执行模型后续使用。来源等级表示证据强弱，不证明需求一定满足。

**当前执行策略**还要求先探索再交接，限制部分编辑，累计调用预算，在完成时校验交接并可能追加提交检查。这些策略来自冻结实验流程，也进入了当前交互主会话。背景设计中的“只呈现、不拦截”不能用来描述当前分支的全部行为。

本报告区分三种耦合：

- **源码侵入**：iCode 的 builder、runner、serializer、UI 等必须知道 Compass 的具体名称或类型。
- **内部 API 耦合**：即便把改动全部移入插件包，只要还访问内部 Agent、history、注入队列或模型工厂，宿主升级仍可能破坏插件。
- **执行行为影响**：增加上下文和维护调用是 Brief 的预期作用；拒绝编辑、把成功改成失败、额外执行主模型则是更强的策略作用。去掉源码侵入不等于这些行为自动消失。

这里的“完全无侵入”指：**宿主一次提供通用、稳定的扩展契约后，Compass 可独立安装、启停和升级，无须专属源码补丁，也不依赖宿主私有对象。** 它不表示插件没有延迟、token 或行为影响。

## 2. 当前流程是什么样

### 2.1 组件及边界

| 归属 | 组件 | 负责什么 |
| --- | --- | --- |
| iCode | Agent 配置、builder、PreparedAgent | 读取配置、构建 Agent、拥有资源关闭责任 |
| iCode | TurnRunner、TurnBindings、backend / kernel | 调用执行、原生 retry、streaming、取消、历史及结果 |
| iCode | 原生工具、审批、模型客户端、会话存储 | 实际执行及宿主设施 |
| Compass | InteractiveCompass | 跨轮任务、宿主适配、执行包装、恢复和收尾 |
| Compass | ExplorationGuard、InteractiveBriefChat | 编辑前置判断、Evidence 捕获、请求前维护和 Brief 投递 |
| Compass | CompassSession / core | G/R/K、Evidence、Claims、维护与 Brief 业务 |
| Compass | SelectedModel、存储 Adapter | 调用当前所选模型完成维护、保存业务制品 |

当前 `core/`、`ports.py`、`runtime/` 没有导入 Chrys 或模型 SDK；已有 AST 测试约束这一点。主要耦合集中在 Adapter 和宿主接线，而不是核心业务算法。核心仍有 git 子进程等 I/O，不能称为完全纯函数。

### 2.2 当前主会话时序图

蓝色为 iCode 组件，橙色为 Compass 组件，红色标注执行行为的侵入位置。图展示主路径，重试、取消和轮询以正文边界为准。

![当前主会话时序图：蓝色 iCode，橙色 Compass，红色行为侵入点](../diagrams/main-session.drawio.png)

### 2.3 按阶段展开

| 阶段 | 当前实际流程 | 对应宿主接入 |
| --- | --- | --- |
| S1 启用与构建 | Agent 的 Basic 页写入 `metadata.compass_enabled`。builder 创建 `InteractiveCompass`，注入所选 profile、会话目录、usage 回调；注册关闭资源和三个工具 | 专属 UI、builder、打包 |
| S2 主执行入口 | TurnRunner 检查 `bindings.compass`；启用时调用 `compass.run(request)`，由它调用原 `backend.run` | runner、bindings |
| S3 恢复与准备 | `begin` 从 `history_state[compass_interactive]` 恢复任务和预算，处理会话归属，安装 Guard 与 BriefChat，投递工作流提示 | history、middleware 链、注入队列 |
| S4 探索与初始化 | 工具照常经过宿主执行。Compass 扫描消息配对实际工具结果、去重；模型单独调用 `start_compass_brief`，核心提取任务、维护 Claims，准备首份 Brief | 原生工具结果的内部元数据、维护模型 |
| S5 Brief 投递与持续维护 | 每次模型请求前捕获新增事实，按触发条件维护；按 revision 和冲突决定是否注入 Brief。交互适配器在相应请求获得完整响应后确认投递；此后 guard 允许其识别到的修改 | 每请求 ChatMiddleware、请求观察、响应完成、注入身份 |
| S6 多轮延续 | 用户追问延续同一任务和预算；需求变更由模型单独调用 `update_compass_requirements`，重新维护与交接。`/new` 开始新任务 | 用户消息识别、保存/恢复、任务归属 |
| S7 完成与提交检查 | 原生 run 返回后验证 handoff，可能将 `Ok` 改为 `Failed`；符合条件时再发起一次 `backend.run` 做 submission check，随后再次校验和末尾维护 | 主执行包装、结果判定、错误上报 |
| S8 保存与关闭 | 将任务账本、预算、去重集合、投递标记等写入状态及制品；重建/关闭时排空维护任务并关闭模型客户端 | serializer、会话历史、PreparedAgent 生命周期 |

三个工具是 `start_compass_brief`、`inspect_compass_brief` 和 `update_compass_requirements`。当前虽使用 `Extension` 声明工具，但由 Compass 手工调用绑定逻辑，并未作为正常发现的完整 Extension 接入。

Evidence 捕获只覆盖主上下文中受支持的 `filesystem.read / filesystem.write / search / shell` 结果。代理陈述另行记录，不当作实际执行证据。当前没有把 Compass 接入子代理和 workflow node 的构建路径，也没有证明支持父子任务共享账本。

交互入口保持原生模型配置、审批和 retry；没有 Compass 墙钟截止，但同一任务跨轮累计 **250 次主请求尝试**，维护调用另计。普通只读轮若没有启动/尝试 Compass、也没有尝试被 guard 识别的写入，可以正常完成并标记 skipped。独立 `python -m compass` 是另一条评测入口，使用专用配置、固定模型策略、工具限制、250 次上限与 11,400 秒截止；不能把它等同于普通主会话。

## 3. 侵入点在哪里，为什么需要侵入

相对原始基线，分支为 92 个文件、+15,342 / -5 行；其中既有 `src/chrys` 代码为 **7 个文件、+64 / -2 行**。没有修改 kernel、provider 编解码器或原生 retry 算法，但少量代码接管了重要控制点。

### 3.1 宿主源码修改与流程一一对应

| 宿主位置 | 流程 | 当前修改 | 为什么目前会放在这里 |
| --- | --- | --- | --- |
| [TUI basic.py](../../../src/chrys/app/tui/screens/agents/panels/basic.py)、[config.py](../../../src/chrys/app/tui/screens/agents/config.py) | S1 | 专用开关与 metadata 保存，ACP 隐藏/清理 | 当前按内置可选能力交付，没有复用正常 Extension 配置入口；这部分已有通用替代 |
| [builder.py](../../../src/chrys/orchestration/engine/build/builder.py) | S1/S3/S8 | 导入并构建具体 Adapter、加工具、绑定内部对象、注册关闭 | Adapter 要拿到所选模型、会话目录、注入器、bindings 和资源生命周期；普通工具声明不提供这些 |
| [runner.py](../../../src/chrys/orchestration/engine/run/runner.py) | S2/S7 | 在原 backend.run 前加入 Compass 分派 | Compass 不只改一次模型请求，还包住整个调用、改判结果并可能追加另一次调用 |
| [bindings.py](../../../src/chrys/orchestration/engine/run/bindings.py) | S2/S7 | 持有具体 InteractiveCompass 类型，添加策略失败上报 | backend 已结束后还要向主执行链报告 Compass 判定失败；普通工具钩子没有这一完成阶段 |
| [serializers.py](../../../src/chrys/service/state/serializers.py) | S3/S6/S8 | 固定透传 `compass_interactive` | 当前把恢复快照放入宿主 history state，serializer 必须保留该键 |
| [platform/__init__.py](../../../src/chrys/foundation/platform/__init__.py) | 独立评测入口准备 | 添加 `CHRYS_CONFIG_DIR` 配置根覆盖 | 为评测隔离配置；它是全进程宿主能力，不是 Brief 算法需求，也不受 Compass 开关约束 |
| [pyproject.toml](../../../pyproject.toml) | 安装/分发 | wheel 同时包含 `src/compass` | 当前随宿主一起发布，尚未建立独立发行包边界 |

“为什么侵入”不等于“这些补丁永远必需”：UI、工具发现是当前实现没有利用已有能力；生命周期、每请求投递、收尾策略则确有公开接口缺口；配置根覆盖属于评测基础设施，应该独立判断是否作为通用能力保留。

### 3.2 没有修改宿主文件，也存在内部契约依赖

Adapter 的 7 个文件直接引用 23 个 Chrys 模块，跨 foundation、kernel、service、orchestration。关键依赖见 [interactive.py](../../../src/compass/adapters/icode/interactive.py)、[middleware.py](../../../src/compass/adapters/icode/middleware.py) 与 [interactive_model.py](../../../src/compass/adapters/icode/interactive_model.py)：

- 直接安装 `ExplorationGuard / InteractiveBriefChat`，访问 Agent 的中间件链和注入器。
- 扫描消息中的工具结果元数据、analytics occurrence identity，区分失败、拒绝和实际执行。
- 用所选模型 profile 调用内部客户端工厂、请求选项、side-call usage 及关闭逻辑。
- 读写 backend history state，协调 core snapshot、任务归属和宿主保存。

把这些代码搬到外部 pip 包，只会减少仓库里的文件，不会自动变成稳定插件。

### 3.3 行为上的侵入及来源

| 行为 | 当前为什么这样做 | 是否 Brief 信息能力必需 |
| --- | --- | --- |
| 首次有效交接前拒绝部分写入 | 保持“探索 → Brief → 修改”的实验流程 | 不是；属于可选择的执行策略 |
| 250 次预算、超过 200 次收尾提示 | 限定评测执行成本，并保留在 UI 任务中 | 不是；可以独立配置，但移除是行为变更 |
| 原生成功转为 Compass 失败 | 保证运行满足 handoff 等有效性条件 | 不是；属于完成判定策略 |
| 追加 submission check | 要求模型对照要求进行最终检查 | 不是；属于调用方流程 |
| 同步维护与动态上下文 | 将新事实转成可供模型使用的 Brief | 是业务链路的一部分；实现可优化，但不是零延迟旁路 |

现有隔离仍应保留：默认关闭、实例级接入、无全局 monkey patch、核心业务不反向依赖宿主、底层 retry/streaming/取消继续由宿主负责。关闭可以绕过运行期接入，但不等于可以独立卸载。

## 4. 最新 Extension 已提供哪些能力

以下以最新 main 的[公开 API](https://github.com/spine-se-lab/iCode-brief/blob/90a3fb99c4d4ab476bdaf595bdace183e54dd7df/src/chrys/extensions.py)和[中文插件规范](https://github.com/spine-se-lab/iCode-brief/blob/90a3fb99c4d4ab476bdaf595bdace183e54dd7df/docs/zh-Hans/guides/extensions/python-extensions.md)为准；这里的 API 已存在，不是待开发清单。

| 现有能力 | 实际边界 | Compass 可以用来做什么 |
| --- | --- | --- |
| 发现与分发 | `chrys.extensions` entry point；用户 extensions 目录；模块级 `extension = Extension()`；启用时导入，模块按进程缓存 | 独立声明和分发工具；不再硬编码工具挂载 |
| Agent 选择与 UI | `profile.extensions`；Tools → Extensions | 替代 Basic 页 Compass 专属开关 |
| `@extension.tool` | 注解生成 schema，ToolContext，ToolError，结果长度限制 | 声明现有三个控制工具，沿用宿主审批/工具事件体系 |
| `@extension.context` | 每个 turn 收集一次，包含 prompt；主用户轮、子代理调用或 workflow attempt 各有自己的 turn | 提供稳定工作流提示、轮首任务概览；不能直接替代同一轮内动态 Brief |
| context 历史重放 | 宿主把 context 作为 reminder 管理，内容变更或压缩后不再可见时可重新呈现；原生重试复用本轮 context | 复用已有上下文与缓存规则；不必重新造轮首提醒机制 |
| `@extension.before_tool` | 查看 kind/参数，返回修改参数或 ToolError 拒绝；位于外部 hooks 与审批前；审批改参数会重跑相关检查 | 承接明确的工具前置策略，但需有正确的当前任务状态 |
| `@extension.after_tool` | 查看/改写结果文本；ToolResult 含 text、failed、rejected、duration_ms | 可做有限结果处理；不足以无损替代当前 Evidence 捕获 |
| 专属目录 | `data_dir` 用户级、`session_data_dir` 会话级；owner-only；fork 复制会话目录，要求存相对路径 | 存放账本、索引和制品，可以自行实现文件 checkpoint 与按需恢复 |
| 三条装配路径 | main、sub-agent、workflow 均通过通用工具/扩展装配 | 各自启用的扩展可获得工具、context 和 hooks；不是自动共享同一个 Compass 任务 |

### 4.1 不能忽略的边界

**轮首 context 不等于每次模型请求 context。** 一次用户轮可能经历多次“模型 → 工具 → 模型”。Brief 要把中途获得的新证据反馈给下一次模型请求，且需要 revision、投递确认、retry 和 compaction 语义。现有 context 的压缩重放能力有价值，但不会在同一轮每个请求前重新调用业务函数。

**after_tool 是结果处理钩子，不是纯只读审计事件。** 钩子可以返回字符串改写模型所见结果；多个钩子按顺序运行，后者看到前者改写后的文本。异常/超时会使结果文本被隐去并以失败提示替代。因此，把可能失败或长耗时的维护直接放进 after_tool，会影响主工具结果。当前 hook/context 默认超时为 10 秒，可配置；提高超时也不会改变这种失败语义。

公开 `ToolCall` 有 name、kind、call_id、arguments 和 context；`ToolResult` 没有退出码、完整结构化结果元数据、附件证据或不可变的原始结果。`call_id` 也不是跨 exchange 唯一 occurrence identity；context.cwd 是主工作区，不能当作每条 shell 实际执行目录。当前 capture 用到的身份和元数据不能直接丢掉。provider 自己执行的 hosted tools、参数校验未通过的调用及外部 ACP Agent 内部工具也不自动成为这些 hooks 的事实来源。

**有目录不等于有宿主协调的状态事务。** 插件已经可以保存文件，且 fork 会复制它们；不能说“Extension 完全没有持久化”。但公开 API 没有承诺插件快照与宿主 history 同步提交、rewind 对齐、未完成维护的排空或实例关闭。这些正是当前 `compass_interactive` 与生命周期接线承担的额外责任。

**有进程缓存的 Extension 模块不等于有会话运行实例。** 不能把一个全局 `InteractiveCompass` 放在模块里供所有 Agent 共用；仅以 session_id 区分也不足以表达同一会话内的父子 invocation。当前公共上下文没有完整的 invocation origin。

此外，正常装配遇到缺失扩展或工具名冲突时会警告并跳过相应扩展，Agent 仍可运行；当前 Compass 手工工具绑定的冲突行为不同。迁移时要明确普通可选模式与“必须带 Compass 才有效”的严格运行，不能把装配成功误判为策略已经生效。

## 5. 只利用现有 Extension，更新后会长什么样

### 5.1 兼容迁移方案：保留行为，收拢已经有替代的接入

如果以完整保留现有行为为前提，近期方案采用**正常 Extension 声明 + 集中的内部 Adapter**。工具和启用配置走公开入口；需要宿主内部能力的部分暂时留在一个边界清楚的 Adapter。这样先减少重复接线，同时诚实保留剩余耦合。

这一步不要求重新设计 core，也不默认删除严格策略。若以后选择“只提供 Brief”的产品模式，应作为单独行为决策，再删除相关控制流。

| 当前侵入 | 近期可做的收拢 | 更新后是否仍有侵入 |
| --- | --- | --- |
| Basic 页专属开关、metadata | 改用 Tools → Extensions 与 `profile.extensions`；为旧配置提供一次明确迁移 | 可删除 Compass 专属 TUI 接线；旧配置兼容仍需迁移处理 |
| builder 手工注册三个工具 | 放入正常 Extension 模块，由 `assemble_extensions` 装配 | 专属工具挂载可删除；工具仍需定位正确的运行实例，实例桥接尚未公开 |
| builder 创建/绑定/关闭 Adapter | 集中为单一内部接入点；基于实际扩展启用与装配结果接入 | **保留**：缺实例工厂、宿主服务和关闭契约 |
| ExplorationGuard 私有挂载 | `before_tool` 有对应执行位置；在状态桥接可用后可迁移 | 可减少 Guard 挂载；**行为门禁仍存在**，并需验收审批重检查、并发及事件顺序差异 |
| 工作流提示 | 稳定轮首提示可评估改用 `extension.context`，保持输入来源与历史语义 | 部分收拢；动态 Brief 仍需每请求 Adapter，不能重复投递两份相同提醒 |
| capture 扫描实际结果 | 保留当前可信采集链，等待公开事实接口补齐 | **保留**：现在直接换成 after_tool 会损失身份/元数据或改变失败语义 |
| 状态/制品目录 | 迁入会话专属扩展目录，统一相对路径与文件格式 | 文件存储路径可统一；精确恢复/保存协调不足前，固定状态桥接仍保留 |
| SelectedModel 维护调用 | 保持已有模型端口，内部客户端访问集中到一个 Adapter | **保留**：公开 ToolContext 不提供所选模型 completion 服务 |
| runner/bindings 包装 | 把严格策略代码与 Brief 业务清楚分开，但暂时保持调用行为 | **保留**：自动工具 hooks 不接管整个 invocation 的完成与追加执行 |
| 随宿主打包 | 可准备独立 extension 发行包；宿主桥接暂时仍约束适用版本 | 能独立分发不等于已能在未修改宿主上运行 |
| 配置目录 override | 与 Brief 接入解耦，归为评测启动器的配置能力 | 如果通用宿主接纳该能力，可不再视为 Compass 专属补丁；否则评测路径仍依赖 fork |

不建议一边保留 capture、一边用 after_tool 重写同一份 Evidence 账本：在没有统一 occurrence identity 前会引入重复计数和事实来源分歧。也不建议为消除一行 serializer 改动，就未经验证改成独立文件恢复并声称语义等价。

### 5.2 近期更新后的流程

1. iCode 正常发现 Compass Extension，用户在 Tools → Extensions 启用。
2. 通用装配注册三个工具及适合的轮首 context；集中 Adapter 创建当前主 Agent 的 Compass runtime，并负责工具调用与实例的正确路由。
3. 原生主执行仍经过暂存的 Compass wrapper；它恢复任务并安装剩余的每请求 Brief 适配。
4. 工具由宿主执行；现有捕获链取得可信事实，维护模型更新账本。可迁移的前置策略通过 before_tool 工作。
5. 每请求 Adapter 根据 revision 投递 Brief、确认消费；宿主继续拥有 retry、streaming 和历史。
6. wrapper 保留 handoff 判定、预算和提交检查；末尾保存、维护排空与关闭继续由集中 Adapter 协调。

**这一阶段的成果是边界变清楚、部分专属接线消失；不是完全无侵入。** 主要剩余点仍是 builder 的运行实例接线、runner/bindings 的完成策略、每请求上下文、内部模型服务和状态保存协调。

### 5.3 如果另行决定改成纯 Brief 模式

纯 Brief 模式只提供任务契约、Evidence、Claims 和上下文，不因交接失败改判主执行结果、不强制追加提交检查，也不以评测预算或探索门禁限制日常操作。这样可显著缩小 runner 包装需求。

但仍需要结束通知来收集最后结果和 flush 状态，仍需要动态上下文、维护模型与资源生命周期。**删掉严格策略也不会让现有 Extension 突然覆盖所有 Brief 需求。** 该模式属于待选择的产品方向，不是本报告批准的变更。

## 6. 完全无侵入：对宿主的具体诉求

目标是让宿主只认识通用扩展协议，Compass 只实现业务协议。下表是建议能力，不是已经存在的 API；名称表示职责，不预设实现类名。优先复用已有提醒、invoker、usage、会话保存机制，不另造一套执行引擎。

### 6.1 纯 Brief 所需的最小能力

| 宿主诉求 | 覆盖流程 / 消除的侵入 | 宿主承担什么 | Compass 承担什么及可观察验收 |
| --- | --- | --- | --- |
| H1 有明确作用域的运行实例与资源生命周期 | S1/S3/S8；去掉 builder 具体类型和资源接线 | 在启用后创建实例，给出 session/invocation 身份；明确重建、取消、关闭及父子作用域；管理 close/drain | 维护业务实例；同进程两个会话不串账本，重建关闭旧资源，子代理不会误用主任务实例 |
| H2 稳定、只读的工具执行事实 | S4/S5；去掉私有消息扫描和结果元数据解析 | 提供 occurrence identity、origin、最终参数、执行位置、真实结果/失败/拒绝及必要结构化元数据；定义原始事实与展示文本区别、未覆盖工具范围；观察失败不改写主工具结果 | 分类与归档 Evidence；重复通知可去重，拒绝调用不当作成功证据，shell 失败无需从文本猜测；插件故障不隐去原工具结果 |
| H3 每次模型请求的上下文贡献与投递确认 | S3/S5；去掉直接操纵 middleware/注入队列 | 允许按请求贡献有身份/revision 的提醒；明确实际携带、完整响应、失败重试、轮询、压缩后再呈现语义；保持历史和缓存所有权 | 生成/选择 Brief；只有真实 Brief 按约定完成投递才确认，失败重试不误消费，压缩后能恢复必要上下文 |
| H4 命名空间状态与保存/恢复协调 | S3/S6/S8；去掉固定 serializer key、history 私有访问 | 在现有专属目录上补通用 checkpoint/load/flush 契约，明确保存、fork、rewind 与状态版本的对齐责任 | 序列化业务 schema、迁移版本、使用相对工件路径；恢复到指定会话节点后账本和投递标记一致 |
| H5 受宿主管理的辅助模型调用 | S4/S5；去掉内部客户端工厂/profile 依赖 | 提供继承有效模型配置的 completion 服务，支持所需结构化输出配置；统一 usage、取消、超时与关闭；不要求暴露密钥 | 维护 prompt、解析、规则校验、提交 revision；主调用与维护 usage 可区分，取消后没有游离调用 |
| H6 调用结束/中止后的只读收尾通知 | S7/S8；去掉为了 flush 而包住 backend.run 的需要 | 明确最后事实已到达的时点、主结果及保存前的有界收尾窗口；不赋予普通观察者改判权 | 收集尾部事实、结束维护和持久化；仅有最终文本/最后工具结果的轮次也不会漏保存 |

H4 不要求把所有制品塞进宿主历史：较大账本可以继续放在 session_data_dir，宿主协调一个小 checkpoint 或版本引用即可。关键是恢复语义明确，而非强制存储形式。

H3 的“确认”必须定义可观察边界：当前交互实现采用完整响应后确认，这不是证明模型理解或执行了 Brief；未来接口也不能承诺无法验证的“模型已理解”。

### 6.2 如果保留现有严格执行策略，还需要额外契约

纯观察/上下文接口不应该隐式获得修改最终成功状态、反复调用主 backend 的权限。要完整保留现有严格流程，有两种明确选择：

- **严格策略留在独立评测 caller**：普通 Brief 插件无侵入，专用运行器负责预算、交接有效性和 submission check。这会改变普通 UI 中的现有策略，不应作为静默迁移。
- **宿主提供显式 invocation policy 扩展**：让启用的策略在约定位置检查完成条件、请求有上限的 continuation、返回可展示的策略失败。调用仍由宿主执行，宿主拥有 ExecutionLease、retry、取消、最终保存与终态事件。

如果要求普通 UI 也完整保留现状，则第二类能力是额外宿主诉求。验收至少包括：追加检查的原因和次数可追踪；原生失败不被覆盖；可见回答不被插件自行重放；取消可以结束追加调用；最终结果及 usage 汇总不重复；调用预算在约定的任务范围内恢复。

before_tool 已能表达部分拒绝策略，但它不会把当前 shell 分类器变成完整写入检测。若产品要求“所有修改必须先看 Brief”的强保证，还需可靠的变更能力边界；若不要求，则如实限定覆盖范围，不能把这个额外能力强加为所有 Brief 插件的前提。

### 6.3 理想情况下的流程与删除清单

理想流程是：**正常发现/启用 → 宿主创建扩展实例并恢复状态 → 原生 runner 执行 → 只读事实进入 Compass → 维护服务更新 Brief → 宿主在下次模型请求携带并回执 → 结束通知/状态提交 → 宿主管理关闭**。严格策略按上一节单独选择。

实现这些契约后，宿主不再需要：

- Compass 专属 Agent UI 与 `metadata.compass_enabled`。
- builder 对 `InteractiveCompass` 的导入、手工工具注册与具体资源绑定。
- `bindings.compass` 和 runner 的 Compass 专属分支。
- serializer 固定白名单中的 `compass_interactive`。
- 将 Compass 强制打进 iCode wheel。

Compass 包则只依赖公开扩展契约和自己的 core/ports。已有配置根 override 是否保留，是独立评测启动能力的决定，不能靠 middleware 注册消除。

**对“自动注册 middleware 是否足够”的准确回答**：它可以是 H3 的实现手段，也能减少 builder 挂载；但必须同时明确实例工厂、依赖注入、执行顺序、生命周期和投递语义。它单独不能补齐 H2/H4/H5/H6，更不能代替严格模式所需的调用方策略。建议向宿主提出上面的业务契约，而不是只要求“允许传任意 middleware 类”。

## 7. 迁移顺序、已知问题与验收边界

### 7.1 保留现有行为时的三步交付

| 步骤 | 交付内容 | 完成标准 |
| --- | --- | --- |
| A 利用已有接口 | 正常 Extension 声明与启用入口；迁移配置；集中内部 Adapter；保留当前行为 | 工具只装配一次；启用失败可识别；关闭没有维护调用；现有任务恢复和策略行为不因接入重排而改变 |
| B 补齐 Brief 最小宿主契约 | H1–H6；将事实、投递、模型、状态与收尾移出私有接入 | 不再直接操作宿主 middleware/history/client；跨 retry、compaction、fork、重建及取消验证；支持范围明确 |
| C 完成独立交付与策略选择 | 独立包；删除专属宿主补丁；严格策略选择专用 caller 或通用 policy | 未修改的宿主可安装/卸载；去掉插件后原生 Agent 可构建运行；普通与严格模式的结果语义各自可验收 |

不要以“移动文件数”衡量完成。核心大文件拆分、后台维护和性能优化可随后进行；先明确 revision、一致性和取消提交规则，再决定异步化。当前没有测量结果支持具体加速比例。

### 7.2 已确认问题，不应被结构迁移掩盖

以下已有源码核对或离线探针证据，细节与日志见[验证记录](../validation/invasiveness.md)。这些不是要求扩展平台额外承担的业务职责。

| 问题 | 已确认事实 | 与迁移的关系 |
| --- | --- | --- |
| 收尾提示误满足 Brief 交接 | `calls > 200` 选择 CLOSING，共用 confirm_delivery 推进 handoff/revision；201 次探针可在无真实 Brief 时通过 handoff | 分离提醒用途与确认；迁到公开 context 也不会自动修复 |
| Windows 审计路径 | RunState.audit 无条件访问 `os.O_NOFOLLOW`；目标类型检查与缺属性替身均发现问题，未进行 Windows 实机运行 | 存储追加能力放回平台 Adapter，保留安全写入约束 |
| 观察分类器不是可靠写门禁 | Python 写文件命令被分类为 reproduce，touch 被分类为 change；探针未执行写入 | 明确策略覆盖范围；更换 before_tool 位置不提高分类准确性 |
| 类型检查范围不完整 | `ty src/chrys` 通过，`ty src/compass` 的 Windows 目标有 21 条诊断 | 独立包应有自身门禁，不能借宿主检查通过宣称业务包通过 |
| 实验冻结检查参与普通启用 | 构造时检查 36 个模块及两段提示词，修改 core 会触发来源校验 | 保留冻结实验版本；产品修复版本应有独立发布与校验责任 |

尚未证实为缺陷：真实 compaction 后同 revision 的再投递、fork/rewind 所有权和预算对齐、长会话扫描成本、额外 submission run 在所有前端的展示一致性。它们应成为迁移验收场景，不应写成已发生故障。

### 7.3 已做验证与本次报告限制

原分支分析已使用锁定 CPython 3.14.10 完成选定的 **249 项离线回归**（含 124 项 Compass 测试），并进行定向风格、类型和最小探针检查。该结果属于当前分支，不代表最新 main 或任何拟议迁移方案已经跑过测试，更不代表全仓库通过。

本次更新重新读取最新 main 的 Extension 与相关装配路径，确认上述能力和缺口；没有修改生产代码，所以没有重复运行业务测试。没有进行在线模型评测、Windows 实机验证或性能测量。后续验收应以本报告的版本和对应场景为依据，不能用历史日志证明尚未实现的目标。


## 8. CodeHelix main 对照：以观察和上下文补充替代执行包装

本节依据 2026-11-20 fetch 后的 CodeHelix-Plugin `origin/main`：`ea3acc98450c4812d0b8b55796a2261d2d05a768`。读取的是 main 的 `plugins/compass-brief/source/`，不是之前 R5 冻结实验归档，也不是该仓库当前检出的其他分支。结论来自源码和补丁核对，未安装旧宿主或运行新的在线任务。

**针对“Brief 不接管 Harness 正常执行”的目标，CodeHelix main 的基础 Compass 更适合作为重构参考。** 第 5、7 节保留严格行为的方案是兼容路径；如果采用这里的产品方向，就应主动移除主执行策略耦合，不再把兼容 wrapper 当作最终形态。当前仍是设计建议，没有改动代码。

### 8.1 先区分挂载、业务触发和主执行接管

builder 负责构造和挂载；runner 负责主执行分派，它们不是同一个位置。当前 fork 已有 Middleware，Evidence 维护和 Brief 投递主要在 `BriefChat.process` 触发。真正不合适的是外围 `InteractiveCompass.run` 同时承担任务恢复、handoff 有效性、主调用预算、追加 submission check 和末尾保存。

所以重构不是“从零增加一个 Middleware”，而是把已经存在的观察/上下文链路提炼成完整插件，并让生命周期通过通用扩展点接入，移除不属于基础 Brief 的执行策略。

### 8.2 CodeHelix 的 Chrys 路径与设想基本一致

1. **模型请求前初始化**：`CompassBriefFeature.before_model_request` 找到真实用户输入，调用 `prepare_request`。尚无任务契约时自动 `start(task)`；有手动维护待办时处理。无需先让主模型完成一个解锁交接。
2. **工具执行后观察**：`EvidenceMiddleware` 先 `await call_next()`，再把实际参数、结果、失败/退出码、执行目录、来源等转换成 `ToolObservation`。采集异常记录警告，保留原工具结果；原工具异常仍向上传播。
3. **业务内部决定维护**：`CompassSession.observe → evidence_recorded → MaintenanceTriggerState` 根据 Evidence 序列、测试、错误、修改等事件判断是否维护。达到条件后完成辅助模型提案、规则校验和 Claims 提交。
4. **下一次请求前提供 Brief**：`before_model_request → brief_additions` 返回上下文 addition；默认 append 策略与活动历史中最近一份 Compass 文本比较，相同不重复追加，压缩移除后可再次投递。
5. **宿主负责落入消息**：通用 `BeforeModelRequestMiddleware` 把 addition 交给 InjectionMiddleware，后者负责身份、重试、checkpoint 和历史落盘；不会把它当作一次新的用户请求。
6. **原生完成后收尾**：订阅 `MainTurnCompleted`，在成功主轮结束、最终保存之前，有 pending 才做有界维护。它不追加主 Agent 执行，不用 Brief 的状态改判主 Agent 成功。

源码：[engine.py](https://github.com/yiikou/CodeHelix-Plugin/blob/ea3acc98450c4812d0b8b55796a2261d2d05a768/plugins/compass-brief/source/package/src/compass_brief/chrys/engine.py)、[evidence.py](https://github.com/yiikou/CodeHelix-Plugin/blob/ea3acc98450c4812d0b8b55796a2261d2d05a768/plugins/compass-brief/source/package/src/compass_brief/chrys/evidence.py)、[session.py](https://github.com/yiikou/CodeHelix-Plugin/blob/ea3acc98450c4812d0b8b55796a2261d2d05a768/plugins/compass-brief/source/package/src/compass_brief/session.py)、[delivery.py](https://github.com/yiikou/CodeHelix-Plugin/blob/ea3acc98450c4812d0b8b55796a2261d2d05a768/plugins/compass-brief/source/package/src/compass_brief/chrys/delivery.py)。

维护和投递是两个决定：新 Evidence 不必每次都调用维护模型；维护结果也不必每个请求重复追加。生成 Brief、判断是否需要投递和宿主实际携带，应分别可观察。

### 8.3 Pi 路径更直接体现“追加上下文，不启动新执行”

main 还提供 Pi Adapter：通过 `tool_result` 为实际执行结果补充 provenance；`turn_end` 读取活动分支事实并更新 core；`agent_settled` 收尾；用 `sendMessage(..., {triggerTurn: false})` 追加带 deliveryId 的持久 Brief。消息说明它是参考数据，不是新用户请求或授权。

Pi 同一工具循环使用自己的消息数组，因此 Adapter 还通过 `context` hook 按原位置同步已落盘、仍在有效上下文内的 Brief；它不临时伪造一份新 Brief，也不启动额外回合。`before_provider_request` 观察最终请求中是否实际包含它。分支切换与关闭使用相应生命周期事件。

源码：[online-extension.mjs](https://github.com/yiikou/CodeHelix-Plugin/blob/ea3acc98450c4812d0b8b55796a2261d2d05a768/plugins/compass-brief/source/package/pi/online-extension.mjs)、[history-delivery.mjs](https://github.com/yiikou/CodeHelix-Plugin/blob/ea3acc98450c4812d0b8b55796a2261d2d05a768/plugins/compass-brief/source/package/pi/history-delivery.mjs)。这是源码接入分析，不等于本次重新证明 Pi 全部线上行为。

两个 Adapter 并非完全同一投递策略：Chrys 比较每请求渲染的文本，Pi 消费 core 的 `delivery_intent` 并以 deliveryId 去重。推荐复用其职责分工，不应声称 main 已把所有宿主时序统一。

### 8.4 为什么更合适，又为什么仍非完全无侵入

| 维度 | 当前 iCode fork | CodeHelix main 基础 Compass | 判断 |
| --- | --- | --- | --- |
| 主执行控制 | 专属 wrapper 包住 backend.run，校验 handoff、可能追加执行 | 请求前上下文、工具完成观察、完成事件 | main 的职责更符合基础 Brief |
| 业务触发 | 维护已经在 middleware；外层混有实验策略 | core 根据事实决定维护，Adapter 提供事实 | 应复用 main 的业务驱动方式 |
| 上下文拥有权 | Adapter 操作内部注入器并维护交接标记 | Feature 返回 additions，宿主通用投递机制落盘 | main 的分工更清楚 |
| 修改业务结果 | 可以阻断部分写入、把成功变失败 | 未在基础包中发现相同 Guard、handoff 判定或 submission-check 主调用 | 不应把冻结实验策略当作 Brief 必需功能 |
| 宿主修改 | 少量直接认识 Compass 的具体接线 | Chrys 安装器仍提供版本化 Feature/历史/状态/完成事件补丁 | 行为耦合更合适，但不能称为零补丁 |
| 内部依赖 | 依赖具体模型、history、Agent 和 bindings | Chrys Feature 仍持有 engine，访问 manifest、writer、usage、内部元数据 | main 也需要进一步适配当前公开 Extension |

Chrys 0.28 的[实际补丁](https://github.com/yiikou/CodeHelix-Plugin/blob/ea3acc98450c4812d0b8b55796a2261d2d05a768/plugins/compass-brief/source/adapters/chrys/0.28/patches/0001-compass-features.patch)仍修改 builder、finalizer、runner/retry 的消息识别及状态系统：runner 的修改主要让内部 Feature 消息不被当成用户任务；finalizer 增加成功主轮结束通知。补丁还留有 Compass 命名的 marker/kind，并非完全业务中立。不能以包放在外部或提供 FeatureDefinition 就判断无侵入。

还有三点不能原样继承为最终设计：

- `_Control` 通过 FunctionMiddleware 按名称接管 Compass 自己的工具，并给子代理 prompt 加 Brief。当前 iCode 已有正式工具注册；应该让工具函数执行自己的工作。子代理上下文也应明确 opt-in 和作用域。
- `observe` 可以同步 await 维护模型，末尾事件也等待维护；它不接管主流程决策，却仍增加等待时间。真正后台化需要处理迟到 revision、取消和分支切换，不是换成 hook 就自动成立。
- 工具采集有异常隔离，不代表所有路径都保证失败不影响主执行。请求前的初始化/手动维护在 callback 中直接 await，通用 middleware 没有为 callback 加统一降级包装。未来要明确普通 Brief 的失败策略，而不能宣称 main 已全面隔离失败。

### 8.5 建议以这条更小的协议为目标

- **观察输入**：宿主提供实际执行事实和必要的用户输入/主模型陈述，保留身份、来源和类型；Compass 自己判断是否需要维护，不能把模型陈述冒充执行证据。
- **准备上下文**：在下一次真正的模型请求前，Compass 返回待投递的 Brief addition 或空；宿主按合法消息位置追加，负责持久化、重试、去重所需身份和压缩后的可见性。
- **生命周期与宿主服务**：提供有作用域的实例、模型辅助调用、状态 checkpoint、结束/取消/关闭通知。这是配套设施，不是把主 runner 交给插件。

默认原则是：Brief 不调用主 backend.run，不改判主任务结果，不为了让最终维护结果被读到而自动唤起新轮。若本轮已结束，新 Brief 可以保存并等待下一次真实请求；主动再执行必须属于另一个明确启用的产品策略。

对于维护时机，可以先沿用 main 的有界同步实现，确保下一请求能看到新 Brief；之后再评估后台维护，并明确“本次用旧版还是等待新版”。普通模式的维护失败应保留 pending 和上一份有效 Brief、显示状态，并允许原生任务按定义继续。它需要设计和验证，不能当作现有实现事实。

**因此，更适合的重构基准是 CodeHelix main 的基础 Compass，而不是 R5 评测运行器。** 宿主仍需补齐第 6 节的观察、动态上下文和生命周期等能力，但无需为了基础 Brief 再提供主执行改判、追加 submission run 或实验预算的策略接口。
