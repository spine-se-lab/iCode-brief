# Compass 接入与演进要求：宿主能力和插件职责

更新：2026-11-27（America/Toronto）。[返回 Compass 导航](../README.md)

## 1. 目标与阅读路径

让 iCode 通过通用扩展机制加载 Compass，Compass 专属接线集中在 Adapter；宿主无需为每个插件增加专属 builder 或 TUI 分支。同时，为 Compass 后续主动异步维护建立统一的 Brief 交付路径。

本文整理已经讨论确认的目标、当前代码事实和后续设计问题。**当前状态：本轮 middleware 改名、按需初始化及启用检查试改已撤回，恢复原有 Builder → `host.prepare()` → `PublicStatements` 接线。下述改进要求保留为待实现事项。**

- **宿主侧：** 扩展接入 → 模型能力 → 支撑未来反馈的上下文交付。前三组是能力分类，不表示实施顺序。
- **Compass 侧：** 命名优化；维护与反馈流程改进。后者分两个有先后依赖的阶段。

已确认的演进顺序是：**先统一交付，作为异步维护的前提；再实现主动异步维护。** 交付版本与状态管理属于统一交付的一部分，不另立项目。采集 middleware 改名是独立的小项。

当前实现核对基于 `codex/compass-main-20261124` 的 `c00a5d3fd7a55f9c9233c886b76f38a6c4d4bb7f`，宿主比较基线是本地 `origin/main` 的 `acefa0ea639bff5c7265f1590630ff1a8d40ce80`。这不是对远端此刻最新版本的声明。早期 [侵入性报告](invasiveness.md) 描述的是历史实现；本文以这里列出的基线说明当前情况。

## 2. 系统边界与当前流程

- **iCode 宿主：** Agent 执行、模型请求链、工具执行、消息历史和通用扩展装配。
- **Compass Adapter：** 适配 iCode 的信息、模型、存储和 UI 接口。
- **Compass 业务模块：** 需求、证据、Claim、维护策略和 Brief。

Adapter 认识 iCode、随其接口变化而适配，是它的正常职责。不能把这种依赖本身认定为缺陷。目标是避免 iCode 反过来点名 Compass，并逐步获得明确的公共接口；不是让 Adapter 完全不依赖宿主。

本节的工具、采集及自动维护流程指**日常 Extension 路径**，不是新版所有入口的统一行为。该路径由扩展机制注册工具和 hooks，builder 额外调用 Adapter 的 `host.prepare()`，创建会话实例并接入响应观察 middleware。Adapter 通过 Compass 自己的 context 回调、`PublicStatements` 和 `after_tool` 分别采集用户输入、主模型公开文本和工具结果。

自动维护在工具执行后的 hook 内同步完成，Brief 附在原工具结果后返回；模型工具和人工命令也可以触发维护。Compass 状态和 ledger 已独立持久化在扩展会话目录。`host.py` 属于 Adapter；产品路径的响应观察 middleware 在 `information.py` 中，同目录 `middleware.py` 的 `BriefChat` 等属于独立评测路径。

维护调用是 Compass 使用自己的提示词发起模型 API 请求，必要时由业务逻辑发起多次请求；没有创建新的 Agent 工具循环。当前 Adapter 复用 iCode 客户端能力，并使用 builder 提供的当前模型配置。这个调用方式保留，不因内部接口依赖而要求立即替换。

相对上述基线，宿主 `src/chrys/` 的修改是 builder、两处 TUI 接线及配置目录覆盖，共 4 个文件、增加 41 行；不含打包、测试和文档。runner、bindings、serializer 和宿主 middleware 文件没有 Compass 专属差异。配置目录覆盖用于环境隔离，应独立于 Brief 接入评价。

**源码改动量不等于全部耦合范围。** 新版 `python -m compass` 独立评测入口的 `HeadlessBackend.attach()` 仍直接访问已装配的 `LoadedAgent`，扩展其工具列表、重设 middleware 链并使用内部 injection 对象；`start_compass_brief` 与编辑门禁、交付确认相连，外层 `CompassRun` 还检查交接并可能追加收尾回合。它没有全局替换宿主函数，但保留内部接口依赖及执行流程约束。此前关于日常路径取消交接门禁和专属收尾的结论，不能推广到该入口。详见 [新旧对比中的范围更正](<../../../../iCode-brief-review/brief-comparison/R5 vs 重构-插件入口.md>)。

## 3. 对宿主的要求

> **共同原则：宿主提供通用能力，Adapter 完成 Compass 接线。**
> 四项已讨论诉求（H1–H4），加一项未来交付能力（H5）。只有 H4 已明确低优先级，其余尚未排序。

### 3.1 扩展接入：消除 builder 与 TUI 的专属接线

#### H1 · 通用扩展初始化与生命周期

**当前限制**　builder 需要点名调用 `host.prepare()`，才能创建 Compass 会话实例并安装观察 middleware。

**宿主提供**

- 通用扩展初始化、关闭入口，以及会话身份、存储等必要资源。
- 恢复、重建和构建失败时的实例所有权与清理约定。
- 让 Adapter 在初始化过程中完成回调和 middleware 接线的能力。

**完成后的效果**　builder 中没有 Compass 专属导入或分支；扩展可正常启用、恢复、重建和关闭，失败时资源可释放，主会话实例不会误用于子调用。

具体接口形式待设计。通用能力在主 Agent、子 Agent 和 workflow 构建路径上的行为遵循宿主规范；Compass 当前仍只接入主会话。已有信息采集继续由 Adapter 适配，不另立采集需求。

#### H2 · 扩展命令与 UI 注册

**当前限制**　`/compass` 及状态界面通过修改宿主命令表和主屏接线注册。

**宿主提供**　通用的命令与 UI 入口注册、分发能力。Adapter 声明入口，并保留命令语义、状态展示和具体 UI 实现。

**完成后的效果**　命令可发现、可执行，状态页可打开，宿主 TUI 不再包含 Compass 专属路由。

扩展关闭后的命令可见性、执行忙碌时的操作行为，在接口设计时明确。

### 3.2 模型能力：分别解决选择与调用

#### H3 · 扩展模型选择配置

**当前限制**　Compass 使用当前主模型配置；设置页里的 Session title、Approval judge、Buddy 是固定内置角色，扩展不能自行声明同类配置项。

**宿主提供**　扩展模型用途的声明、选择和配置解析能力，支持“跟随主模型”或“单独指定模型”。

**完成后的效果**　用户可单独选择 Compass 维护模型，主 Agent 的模型不变，宿主无需增加 Compass 专属设置字段或 UI 分支。

设置位置、配置作用域、切换生效时机和所选模型不可用时的行为待讨论。

#### H4 · 公开、通用的模型调用接口

**优先级：必要，低优先级。当前调用方式保留。**

**当前基础**　Adapter 已能复用 iCode 内部客户端发起维护请求，没有已确认的功能故障；适配内部接口变化本来就是 Adapter 的职责。

**宿主提供**　明确支持的公共模型 API 调用接口，复用模型配置、凭据和用量记录。

**完成后的效果**　插件通过公共接口取得模型结果和用量，不创建新的 Agent 执行循环。接口签名及异常、取消约定后续设计。

H3 决定**选哪个模型**，H4 决定**通过哪个公共接口调用**，可分别推进；H4 不阻塞 Compass 的流程改进。

### 3.3 上下文交付：为未来统一反馈提供入口

#### H5 · 扩展上下文追加能力

**状态：未来需求，支撑 Compass 统一交付。**

**当前基础**　已有 `InjectionMiddleware` 和 `SystemReminderMiddleware`，但没有直接面向 Extension 的通用提交入口。Extension context 按用户回合采集；用户消息注入还关联输入 UI 和 `UserInjectResult`，两者都不能直接等同于插件在回合内提交提醒。

**宿主提供**　扩展提交补充内容，由宿主在下一次主模型请求边界加入上下文：

- **宿主负责：** 会话/执行归属、插件来源标识、请求携带记录和历史一致性。
- **Compass 负责：** 选择交付哪个 Brief 版本。

**完成后的效果**　插件内容不必附着工具结果，也能进入后续请求；重试、取消和会话切换不会错投或错误确认交付。记录进入请求，不代表供应商已成功收到或模型已经采纳。

当前执行结束后的未交付处理待定。不包含自动唤醒 Agent、新开用户回合或额外执行一次 Agent；尚未做实现原型和工作量验证。

## 4. 对 Compass 自身的要求

### 4.1 命名优化

将 `PublicStatements` 改为 **`CompassLLMResponseCaptureMiddleware`**。保留现有采集行为，只记录主模型公开文本，不采集 reasoning。此命名改动已随本轮试改撤回，当前源码仍为 `PublicStatements`。

由 Compass Adapter 更新定义及引用，验证流式和非流式采集行为保持不变。按需初始化方案保留为讨论结论：先确认当前会话启用 Compass，再复用实例，或创建并加载持久化状态；不能根据磁盘记录推断启用。该方案当前未实现。

初始化不另设第三个 middleware。若后续实施按需初始化，仍需明确模型配置传入、构建归属和关闭清理；当前宿主尚未提供自定义模型 middleware 自动装配机制。

### 4.2 维护与反馈流程改进

将维护结果统一保存在 Compass 状态中，由模型请求前的 middleware 交付，进而让维护能够独立于主 Agent 执行。**统一交付是异步维护的前提，两个阶段属于同一项流程改进。**

> **演进顺序：第一阶段统一交付 → 第二阶段主动异步维护。**
> 交付版本与状态管理属于第一阶段，不单列需求；第一阶段仍保持同步维护。

#### 第一阶段：统一交付

**改变交付位置：** 把 Brief 自动反馈集中到模型请求前的 `CompassBriefDeliveryMiddleware`。

保留自动 hook、模型工具和人工命令等维护入口。它们负责触发维护、更新并保存结果；交付 middleware 统一判断是否存在待交付版本，再通过宿主通用注入能力追加上下文。第一步仍保持同步维护，不同时引入后台调度。

**一并管理交付状态：** 记录最新已提交版本和对应交付状态，区分维护成功和进入请求。持久记录和交付记录保留在现有 Compass 数据体系中，运行时可以读取会话内状态。

版本记录是讨论中的实现方案：确认第 9 版已交付时，不能清掉新生成的第 10 版。具体字段和恢复规则在实现时确定。

**保留查询与展示：** `inspect_compass_brief` 仍返回用户或模型明确查询的记录，TUI 仍展示状态。更新工具返回操作结果、完整 Brief 走统一交付是候选方案；具体返回格式需同步更新工具说明，避免两条路径重复携带完整 Brief。

**分工与依赖：** Compass Adapter 和状态层负责，利用宿主的扩展接线及上下文追加能力；模型配置和公共模型调用接口不构成必要前置。

**验证重点：** 不同触发入口的自动反馈均经同一入口交付，只发送已提交版本，不重复新增同一版本，也不漏掉更新版本。

#### 第二阶段：主动异步维护

**改变维护执行方式：** 统一交付完成后，Compass 根据采集的信息判断维护条件，调度后台维护，不再让普通工具返回路径等待维护模型完成。完成后提交新版本，由统一交付机制在后续模型请求前送入上下文。

例如：测试结果触发维护；主 Agent 继续执行；下一次请求到来时维护尚未结束，就继续而不追加新 Brief；维护完成后，后续请求携带新版本。此前已经交付的内容按正常历史机制保留。

Compass 负责维护调度，Adapter 对接宿主生命周期；这一阶段不要求改动需求提取或 Claim 维护算法。

**待讨论的调度规则：**

- 维护期间新增证据或用户修改需求，如何保留并合并后续工作，以及是否接受当前维护结果。
- 主 Agent 准备结束但维护尚未完成，是等待、限时等待还是保留到以后交付。
- 会话关闭、切换、重建或用户取消时，维护任务如何收尾，结果如何归属。
- 维护失败如何保留待处理证据并安排重试，显式更新工具如何等待或报告进度。

这些是异步化引出的设计问题，不是当前同步实现的已确认缺陷。具体单任务/合批策略尚未批准。

**验证重点：** 维护期间主 Agent 能继续执行，证据不会遗失，未完成状态不会被交付，完成结果沿第一阶段机制进入正确会话的请求。

## 5. 保留原则与范围

- 宿主依赖集中在 Adapter；接口变化需要适配是正常职责。
- 现有模型 API 调用可继续使用，不等待 H4 才推进其他改进。
- 持久化完整状态及交付记录；demo 的完整 Brief 是刻意配置，不据长度认定缺陷，不自动增加截断、摘要或 Claim 折叠改造。
- 用户输入、模型公开文本和工具结果的采集路径已确认，不额外增加一项“信息观察接口”诉求。
- 需求提取、证据分类、Claim 覆盖判断和触发阈值尚未系统评审，本次不提出算法修改。
- 结构化 Shell 退出码等工具元数据曾作为建议提出，未确认纳入本次要求。
- 不扩大到新 Agent 唤醒、跨会话主动执行、子 Agent 共享账本或独立发行包重构。

## 6. 规范、实现依据与后续验证

现有公开接口以 [Python 扩展指南](../../zh-Hans/guides/extensions/python-extensions.md) 和 [`chrys.extensions`](../../../src/chrys/extensions.py) 为准。H1–H5 是对这些能力的演进要求，不是已发布 API；尚无新签名规范。

Compass 背景设计参考 [三工具接入审核](../TOOL_INTERFACE_REVIEW.md)、[自动维护与工具结果反馈](../AUTOMATIC_MAINTENANCE_REVIEW.md) 和 [迁移记录](../MAIN_MIGRATION_20261124.md)。历史文档的旧接线、命名和验证结论不自动代表当前实现。

本轮核对的主要源码：

- [宿主 builder](../../../src/chrys/orchestration/engine/build/builder.py)、[Adapter 初始化](../../../src/compass/adapters/icode/host.py)、[会话实例](../../../src/compass/adapters/icode/tool_session.py)。
- [信息采集与响应 middleware](../../../src/compass/adapters/icode/information.py)、[工具和 hooks](../../../src/compass/adapters/icode/tools.py)、[维护 gate](../../../src/compass/gate/controller.py)。
- [辅助模型调用](../../../src/compass/adapters/icode/interactive_model.py)、[宿主模型设置](../../../src/chrys/foundation/config/settings.py)。
- [请求 middleware 链](../../../src/chrys/kernel/middleware.py)、[消息注入](../../../src/chrys/service/agent_middleware/injection.py)、[系统提醒](../../../src/chrys/service/agent_middleware/system_reminder.py)、[扩展 context](../../../src/chrys/service/agent_middleware/reminders/extension_context.py)。

本文的未来能力验收条目仍是后续实现目标。本轮试改及专用测试已撤回；原有原生接入测试保留，不以撤回前的测试结果证明待实现能力。未运行新的付费实验。
