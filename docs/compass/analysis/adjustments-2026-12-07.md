# Brief 四项调整与后续讨论

日期：2026-12-07；更新：2026-12-08（America/Toronto）。[返回 Compass 导航](../README.md)。

讨论对象：`iCode-brief-yisen-latest`。BRAVE 按 brief 理解，Compass 是承载它的插件。

按 Review、Inspect、生态报告、Adapter 重构组织四项调整。第 1、2 点保留初始描述；第 3、4 点沿用初始结构，将后续讨论融入对应内容。本文区分调整目标、已核对的实现与尚待验证的备选方案；源码链接指向本机被审查的工作树。

## 调整点 1

### 描述

**第一点：Review 要承担收尾复查的责任。**

当前 [review_brief()](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/implementation/gate/controller.py:377) 确实是先做普通维护，再根据账本生成提醒，要求主 Agent 去 Inspect 和判断。

你希望改成：

- 先统计已有引导的实际效果：符合调用条件的任务中有多少调用 Review，是否发生在提交／结束之前，以及返回后有没有继续处理问题。
- 普通维护之后，再做一次专门的收尾复查：检查仍为 `!`、`?` 的 Requirement 及证据薄弱的 Claim。
- **先复查并更新 Claim，再更新关联 Requirement 的状态和依据。** 这里更新的是需求的满足情况，不是修改用户原始要求。
- 最后给主 Agent 的是已经整理过的未决事项：哪里不确定、缺什么证据、建议采取什么行动；若不处理，建议明确说明理由。

这样能减少主 Agent 自己重新解读状态的负担。但“建议处理或解释”仍是软约束；若要保证不能忽略，还需要另行定义检查或阻断机制，不能仅凭提示词承诺。

## 调整点 2

### 描述

**第二点：Inspect 成为通用的历史与依据查询工具。**

我理解有两项独立变化：

- 放宽工具描述，让“了解此前发现、检查记录、判断依据、相关历史”都成为正常调用理由。
- 保留 ID 精确查询，再支持自然语言查询：从当前 brief 中寻找相关 Claim，返回 Claim ID、内容和匹配理由，必要时再沿 Evidence ID 查看原始依据。

自然语言匹配可以调用一次 LLM，但它仍是查询行为，不应顺带修改 Claim 或触发维护。现有描述中的 “no … maintenance call” 可以保留其语义，不能再笼统暗示整个查询过程绝不调用模型。

## 调整点 3

### 描述

**第三点：生态报告要围绕 brief 的接入需求，为 iCode 主干改动提供依据。**

报告有两个目的：明确 brief 对宿主的依赖及 iCode 需要提供的能力；为当前共享运行实例方案提供业务和工程依据。**本轮保留“进程内常驻组件＋持久化”的架构，由 iCode 配合完善插件装配、生命周期绑定和上下文交付。**

报告应按 Input / Processing / Output 调查 pi、DSH、Claude Code、Codex、OpenCode 等生态。每项能力都要回答：brief 用它做什么、宿主通过什么公开接口提供、触发时机与作用域是什么、有哪些优势和约束、可以怎样参考到 iCode。具体产品、版本和官方依据应明确；未支持或未核实的能力应分别标注。

#### 输入：四类信息如何取得

| 输入 | brief 的用途 | 报告需要查清的内容 |
| --- | --- | --- |
| 工具调用的输入、输出和执行状态 | 收集操作与验证证据，触发维护 | Hook 或其他事件接口；覆盖范围、时机和字段完整性 |
| LLM response | 采集模型输出中的判断和 Claim | 模型事件、Hook 或 Middleware；能否取得所需响应内容 |
| Session 基本信息 | 定位当前会话、绑定实例和持久化目录 | Context 或会话 API；身份、目录、模型等依赖如何传入 |
| 已执行的历史轨迹 | 恢复状态、追溯依据及补齐记录 | 历史 API 或轨迹读取；可见范围、顺序和恢复能力 |

采集入口应在所需事件发生前就绪，报告要区分实时观察和历史读取。当前 after-tool 路径依赖工具执行才能触发，不能把这个限制泛化为所有生态的 Hook 都只能在工具调用时工作。

#### 处理中：共享运行实例与宿主接入

**共享运行实例是当前方案的明确需求。** Hook、Tool 和 Middleware 共同操作同一份 brief 运行状态；共享范围随当前会话和 Agent 构建绑定，不是整个宿主进程共用一个全局实例。运行对象可在重建时更换，业务状态通过持久化延续。支撑这一需求的理由有四层：

1. **业务上需要连续协调。** Hook 收集证据，Review 更新 Claim 和 Requirement，Middleware 交付新版 Brief。这些入口必须共同推进证据处理进度、维护任务、Brief 版本和交付状态。
2. **当前共享实例承载运行期间的协调。** 运行实例统一管理这些状态、依赖和资源复用；持久化负责保存与恢复。二者互补，当前“常驻”指 iCode 进程内的组件，不是独立服务进程。
3. **替换实例方案会转移而非消除这些职责。** 延迟创建仍需依赖获取与 Middleware 接入；存储协调需要另建并发与状态提交机制。它们意味着插件侧额外重构，不能自动补齐宿主缺少的接入能力。
4. **多个生态已有正式机制支持有状态扩展及其生命周期。** pi 支持进程内扩展、会话启动／关闭事件、内存状态恢复和持久化；OpenCode 支持插件 `setup`、卸载清理以及工具、会话 Hook 注册。由这些机制可见，宿主为持续运行的扩展提供初始化、状态访问和清理入口，是已有实践，有理由成为 iCode 的通用扩展能力。这里的参考是能力与职责，不要求各生态都采用相同的会话实例或 Middleware 实现。[pi 官方扩展文档](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md#long-lived-resources-and-shutdown)、[OpenCode 插件生命周期与 Hook](https://opencode.ai/docs/build/plugins/server/)

**Middleware 是持续采集模型响应、向后续请求交付 Brief 的自然接入位置；配合宿主的实例创建和生命周期绑定，是与当前架构直接匹配、改造范围较小的接入方式。** 共享实例由 Adapter 创建和绑定，宿主提供依赖并承担生命周期清理，Middleware 负责持续采集与交付。不能把这些职责概括成“Middleware 只负责初始化”，也不应把共享实例的创建完全归给 Middleware。

当前 Builder 提供依赖并调用 Compass `prepare()`，Adapter 创建实例、登记清理，返回的对象再通过 `before_run()` 装入采集和交付 Middleware。这条路径已经接通，但依赖 Compass 专属 Builder 接线；插件声明尚不能完成这部分自动装配。[prepare](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/adapters/session/__init__.py:17)、[before_run](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/adapters/middleware/capture.py:97)

报告应据此比较各生态如何加载扩展、提供运行依赖、绑定实例、处理恢复／重建／释放，以及注册模型处理入口。对 iCode 的目标是：**通过插件级装配机制承接实例绑定、生命周期管理和 Middleware 自动注册，替代现有 Compass 专属 Builder 接线。**

#### 输出：进入模型上下文，并保留插件来源语义

brief 的结果必须进入后续模型请求。报告需要比较交付入口、触发时机、来源标识、界面展示，以及如何确认内容实际进入请求；交付确认不等于模型已经采纳。

当前 after-tool 交付依赖工具触发；复用面向用户输入的 Injection Middleware，则会让 brief 返回被当作真人追加输入，混淆界面与输入处理语义。对 iCode 的诉求是：**提供具有插件来源标识、独立展示策略和明确交付时机的上下文消息。** “Tool Injection Middleware”可作为设计方向，消息结构与模型协议映射应在报告建议中明确。

pi 的自定义消息可带 `customType`、控制 `display` 并进入模型上下文，为分开处理插件来源与展示提供了直接参考。这类宿主消息语义不要求模型供应商新增协议角色。[pi 自定义消息](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md#piregistermessagerenderercustomtype-renderer)

#### 报告应形成的结论

报告最终应交付：按上述三块组织的能力对照及官方依据；针对 iCode 当前缺口的具体变更建议；可观察的验收条件。重点推动两项变更：

- **插件级装配与 Middleware 自动注册：** 启用插件后，宿主提供所需依赖，Adapter 创建／绑定实例并注册采集、交付入口；重建或关闭时执行清理，不再添加 Compass 专属 Builder 代码。
- **具有插件来源语义的上下文交付：** 新版 Brief 在约定时机进入后续模型请求，保留来源和交付状态，并按独立策略展示，不被处理成真人追加输入。

验收应覆盖：Hook、Tool、Middleware 访问同一绑定实例；所需事件开始时采集入口已就绪；恢复和重建后状态延续、旧资源释放；请求中实际包含待交付 Brief，且界面与输入流程保留插件来源语义。

延迟初始化、首次 Hook 安装、历史回补、事务存储和独立服务等替代路径，保留为[备查回复](#第三点备查回复)，用于回应替代方案建议，不列为本轮重构任务或正文论证主线。

## 调整点 4

### 描述

**第四点：插件配置声明入口，Adapter 承接宿主，Implementation 执行业务。**

两层跳转的目的是把 brief 对宿主的依赖收拢到明确的接入点。配置负责声明，Adapter 负责转换，业务实现负责需求、证据、Claim 和 Brief 的处理。

```text
宿主：iCode
  |
  | 加载 Compass 插件，装配扩展入口（目标）
  v
Compass 插件：plugins/compass/
  |
  +-- 第一层：声明扩展点及其入口
  |   icode.plugin.yaml                 插件总清单
  |     |
  |     | 引用配置文件                  call 指向第二层
  |     +-- tools/compass.yaml       -> adapters.tools
  |     +-- hooks/compass.yaml       -> adapters.hooks
  |     +-- contexts/compass.yaml    -> adapters.context
  |     +-- session/compass.yaml     -> adapters.session
  |     +-- model/compass.yaml       -> adapters.model
  |     +-- middleware/compass.yaml  -> adapters.middleware.*
  |     +-- ui/compass.yaml          -> adapters.ui.command
  |
  +-- 第二层：extensions/compass/adapters/
  |   接收宿主回调，转换参数、身份、依赖和返回结果
  |     |
  |     | 调用业务接口
  |     v
  +-- 实现层：Implementation / Script
      Claim / Requirement / Brief / Review / Inspect

运行时：

宿主（iCode） <----> 第二层：Adapter <----> 业务实现
              回调 / 返回           调用 / 返回
                                         Implementation / Script
                                         Claim / Requirement / Brief
                                         Review / Inspect
```

这里是一个 Compass 插件中的多类扩展点配置，Hook、Tool、Session 等不是各自独立的插件，也不意味着每份配置创建一个实例。上图采用当前文件名；右侧简写到 Adapter 模块，YAML 中的 `call` 实际指定具体函数或类，例如 `tools/compass.yaml` 中的 `review_compass_brief` 指向 `adapters.tools:review_compass_brief`。

配置在装配时生效，运行时直接调用已注册的 Adapter。图中宿主统一加载和装配是目标职责划分；当前这些声明位于总清单的 `x-compass-integration.extension_points` 下，由插件自己的注册器读取，Session、Middleware、UI 仍明确标记为需要宿主接线。

#### 第一层：插件配置声明扩展点

Compass 根目录下的 Hook、Tool、Context、Session、Model、Middleware 等 YAML，声明每个扩展点调用哪个 Adapter 入口、使用什么选项，由插件总清单统一引用。

这一层主要在装配时生效：读取配置、解析入口并完成注册后，运行时直接调用已注册的 Adapter，不必每次经过 YAML。当前 iCode 尚未直接支持的声明可以按目标结构准备，但需标清哪些由插件自身读取、哪些仍需宿主接线。

#### 第二层：Adapter 转换宿主接口

YAML 指向 Adapter 的函数或类。Adapter 接收宿主对象，处理身份、字段转换和资源绑定，再调用 Implementation 或相应 Script 中的具体实现。按外部依赖划分职责：

| 接入点 | Adapter 的职责 |
| --- | --- |
| Hook | 将工具输入、输出和执行状态转换成 brief 的观察数据 |
| Tool | 接收调用参数，定位当前实例，调用查询或维护功能并转换结果 |
| Context | 获取回合上下文、用户原文等宿主信息 |
| Session | 对接实例创建、绑定、恢复和释放 |
| Model | 将 brief 的模型调用需求适配到宿主模型接口 |
| Middleware | 接入模型请求／响应，采集响应并交付 Brief |

Context 是宿主接入机制，“输出进入模型上下文”是交付目标，二者不能混为同一职责。各 Adapter 可以有自己的包装对象，但共同访问当前会话的 brief 状态；具体实例与生命周期见第三点。

#### 实现层与当前重构落点

Claim 更新、Requirement 评估、Review 复查和自然语言检索等业务逻辑留在 Implementation 或相应 Script 中。宿主对象的转换与注册逻辑留在 Adapter，业务实现通过约定的数据和接口与它交互。

当前已具备部分结构：[插件总清单](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/icode.plugin.yaml) 引用了各扩展点 YAML，[registry.py](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/adapters/registry.py) 读取声明并解析 Adapter 入口，`adapters/` 与 `implementation/` 也已分开。

接下来应逐个核实职责与调用边界，确保配置只声明接入、Adapter 只承担宿主适配、业务逻辑留在实现层。插件 YAML 能驱动内部注册，不等于 iCode 已支持全部自动装配；当前仍有 [pyproject.toml](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/pyproject.toml:104) 注册和 [Builder 专属接线](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/src/chrys/orchestration/engine/build/builder.py:855)，其运行机制归入第三点讨论。

## 第三点备查回复

以下保留替代路径、当前接线细节和试改历史，供被问及“为什么不换一种实现”时使用。本轮确定的方向仍是保留当前共享实例方案，由 iCode 完善接入能力。

<details>
<summary>展开：当前接线细节、延迟接入与替代状态协调方案</summary>

### 当前接线细节

当前实例创建、生命周期登记和 Middleware 装配通过以下流程接通：

1. Builder 提供当前模型等依赖，调用 Compass `prepare()`。
2. `prepare()` 创建 `ToolCompass`，加载检查点，登记实例，包装用户输入回调。
3. `prepare()` 把 `compass.aclose` 登记给宿主 `PreparedAgent`，负责构建失败及资源释放时的清理。
4. `prepare()` 返回兼任 ContextProvider 和 ChatMiddleware 的采集对象，Builder 将其加入 `context_providers`。
5. 宿主运行时调用该对象的 `before_run()`，装入采集和交付 Middleware。
6. 后续每次模型响应由采集 Middleware 记录，每次请求由交付 Middleware 检查待发送 Brief。

因此，实例由 Adapter 创建，生命周期清理由宿主资源所有者承担；Middleware 提供持续采集、交付的执行入口。实例创建即使延迟，Middleware 仍有持续用途。[prepare](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/adapters/session/__init__.py:17)、[before_run](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/adapters/middleware/capture.py:97)

实例查找和存活也需区分：`_SESSIONS` 是 Adapter 模块级的弱引用查找表，按会话目录和 session ID 查找；它不负责让对象存活。关闭回调的绑定方法、用户输入回调闭包等强引用持有实例。Middleware 则可通过构造参数直接持有关联对象。

当前已经分阶段初始化：外层 `ToolCompass`／Gate 在构建时创建，`CompassSession` 在 `Gate.ready()` 中按需创建或恢复，模型客户端在首次实际调用时创建。初始化不等于立即调用模型维护。[Gate](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/implementation/gate/controller.py:54)

### 延迟接入与历史回补

如果所有接入都推迟到第一个工具 Hook，之前可能已经发生用户输入、模型请求和产生工具调用的模型响应。工程上可以通过宿主历史、轨迹日志或更早的回调暂存来补齐，因此这是可行的备选方向，不能仅因需要额外工作就判定不可行。

但要区分两个目标：

- **补齐记录**：事后读取输入、响应、工具记录，恢复 brief 状态。
- **保持原有干预时机**：例如让恢复出的 Brief 进入第一次模型请求；该请求已经发生后，就无法事后补回这一时机。

如果接受“首次工具 Hook 后才开始介入”，并能补齐之前的信息，延迟方案可以成立。没有工具调用的会话，需要另设触发入口，或者明确不启动 brief。能否完整回补，仍取决于宿主实际保留和开放了哪些信息。

### 替代方案与历史试改

**延迟初始化与 Hook 安装的备选路径。**

延迟初始化可以保留上述职责划分，只把实例创建推迟到首次使用。此前试改（聊天「分析并梳理 brief 插件实现」）曾新增 `CompassRuntimeBinding` 和 `ensure_compass_runtime()`：先检查当前会话是否启用 Compass，再复用实例，或创建并加载磁盘状态。用户输入、模型响应、工具和命令共用这一入口；不能因为磁盘有旧数据就自动启用插件。

当时 Binding 保存模型配置、会话目录、实例引用和关闭责任，但这些依赖与 Middleware 装配仍来自 Builder。删除 Builder 接线后，没有替代入口安装 Middleware，也没有完整传入创建所需的 Binding。最后按用户要求撤回试改。

当时的结论是：**延迟创建逻辑可以实现，但试改没有完成去掉 Compass 专属 Builder 接线的目标。** 不是实验已经证明延迟创建不可行，也不是已经验证了“首次工具 Hook 安装 Middleware”的完整方案。[历史讨论整理与撤回状态](requirements.md#41-命名优化)

进一步把 Middleware 安装也推迟到首次工具 Hook，原则上可作为工程备选。不过，当前公开 `ToolContext` 只有会话、目录等信息，没有当前 Agent、模型调用链或 Middleware 安装接口。[ToolContext](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/src/chrys/extensions.py:86)

要实现它，需要额外解决：

- 取得当前会话正在执行的调用链；
- 确定安装后是否影响当前运行的下一次模型请求；
- 避免每个 Hook 重复安装；
- 处理 Agent 重建、模型切换和资源释放。

当前内核会在准备运行时组合 Middleware，因此仅修改 Agent 配置列表，不能直接假定正在执行的运行会看到变化。[运行装配](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/src/chrys/kernel/agent.py:970)

备选做法包括增加运行时注册入口，或者提前装入轻量转发 Middleware，等首次 Hook 创建 brief 实例后启用处理。后一种仍保留提前接线，但推迟业务实例创建。两种都需要进一步接线和验证，不能作为当前已完成的替代方案。

这一路径还需要结合本备查部分的输入回补和干预时机评估。延迟初始化、运行时安装和状态协调方式应分别比较，不能把推迟创建实例等同于已经解决 Middleware 接入。

与当前方案相比，还可以采用按次执行的处理器，或把 brief 放到独立服务进程中。三种形式的区别如下：

| 方案 | brief 在哪里运行 | 状态如何共享 |
| --- | --- | --- |
| **进程内常驻组件＋持久化（当前）** | iCode 进程内 | 多个入口调用同一运行实例 |
| **按次执行的处理器＋事务存储** | 每次回调临时执行，可在同一或不同进程 | 通过存储读取、更新和协调状态 |
| **独立常驻服务＋持久化** | 单独的进程／服务 | 宿主通过 HTTP、IPC 等接口调用，由服务统一管理状态 |

当前没有独立的 brief 服务进程。iCode 退出，运行组件也结束，留下的是持久化数据。

**共享运行实例与事务存储的区别，在于运行期间由谁协调最新状态。**

假设 Hook 刚收到测试结果，随后 Review 要处理：

**进程内常驻组件＋持久化：** Hook 找到会话的运行对象，把证据交给它并保存；Review 找到同一个对象，通过它读取证据、执行维护；Middleware 也访问这个对象取得待交付结果。需要串行的操作通过共享锁协调，磁盘记录负责持久保存和恢复。当前不是等到退出时才落盘。

**按次执行的处理器＋事务存储：** Hook 可以使用临时对象将证据提交到数据库后结束；Review 使用另一个对象读取状态、执行维护并提交；Middleware 再查询待交付版本。不同对象没有共享内存锁，协调依靠事务、版本检查或跨进程锁。

例如 Review 基于版本 10 开始维护，期间 Hook 又提交了新证据。Review 提交时必须识别状态变化，保留新证据，并按约定接受、合并或重算结果。原子写文件只能防止文件写一半，不自动防止旧状态覆盖新状态。

| 对比项 | 进程内常驻组件＋持久化 | 按次执行的处理器＋事务存储 |
| --- | --- | --- |
| 后续入口取得状态 | 找到同一个运行对象 | 重新查询存储中的权威状态 |
| 是否长期保留 brief 对象 | 在绑定的运行环境内复用 | 不一定，可以按次临时创建 |
| 并发协调 | 共享锁及对象内的协调逻辑 | 事务、版本检查、跨实例锁等 |
| 模型客户端等资源 | 方便复用、统一关闭 | 各自创建释放，或另设资源管理 |
| 跨进程执行 Hook | 不能直接共享 Python 对象 | 通过存储共享业务状态 |
| 主要工程成本 | 实例归属、重建和清理 | 状态读写协议、并发提交和恢复 |

**两者都有持久化。第二种让持久化存储同时承担运行期间各入口的协调职责。** 这需要处理证据去重和游标、版本提交、交付确认；存在后台工作时还要处理任务领取与失败恢复。当前 `SessionStore` 的加载、校验、保存及实例内 `asyncio.Lock`，不等同于多实例事务协调层。[当前存储实现](/Users/yiikou/WorkSpace/SPINE/iCode-brief-yisen-latest/plugins/compass/extensions/compass/implementation/persistence/session_store.py:15)

状态协调方式与初始化时机是两条独立的轴：进程内共享实例也可以首次 Hook 才创建，事务存储方案也可以提前注册 Middleware。持久化协调能够替代“共享同一个 Python 对象”，但不会自动提供模型响应采集、请求前交付或后台任务执行机会。

</details>
