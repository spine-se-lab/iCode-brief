# Compass 插件包预览版

版本：0.2.15-preview.2。按《iCode Plugin / Bundle 设计方案》v6.4 第四节整理的作者包。

## 这版提供什么

### `-jy` 分支：显式 review 的需求状态核验

`review_compass_brief()` 在原有普通维护、收尾维护之后，核验全部 R/K 及其关联的有效 Claim 和 Evidence，直接更新 `coverage.level`（空、`!`、`?`）和 `reason`。Claim 内容、关联和普通维护的 `commit()` 保持原逻辑；一轮结束时的自动收尾维护不增加这一步。

输入按 Requirement 分组，并根据所选模型的窗口、输出限制分批；批内共享 Evidence 去重。全部批次成功且输入没有变化后才统一写回。单组过大、超出批数/时间预算或任一批失败，均报告未完成，不提交部分判断。输入用 UTF-8 字节数保守限额，给输出和协议开销预留空间，不是模型的精确 tokenizer。

Brief 只更新状态标记，不逐条展示核验解释。解释保存在账本中，通过 review 工具的未决清单和按 ID 查询返回；Brief 沿用原有交付路径。读取和恢复保留有效结果，关联依据失效时清除对应旧结论；普通维护提交时保留关联、Claim 及下层支撑 Claim 未变化的核验状态和解释，只重算受影响项；显式替换需求时清除旧核验结果。重复 review 只有在完整输入指纹相同且结果仍有效时复用，不再仅因标记相同复用旧解释。

本分支变更与验证见 [2026-12-09 验证记录](../../docs/compass/review/2026-12-09/README.md)。`source-map.json` 保留原始来源摘要，更新本地 bundle 摘要；新增本地文件没有上游来源摘要。

### 插件包结构及上游版本记录

- `icode.plugin.yaml`：插件级配置。声明扩展、文本命令、可选评测 agent 和日常绑定；`x-compass-integration.extension_points` 引用下面每个扩展点文件，`requires_host_wiring` 列出需要宿主接线的点。
- `tools/`、`hooks/`、`contexts/`、`lifecycle/`、`model/`、`middleware/`、`ui/`（第一层）：每个扩展点一个文件夹，里面一个 `compass.yaml`，写明该点调用哪个函数（`adapters.<模块>:<函数>`，相对于 `extensions/compass/`）及其选项，是唯一的注册来源。
- `extensions/compass/__init__.py`：读取上面的配置，经 `adapters/registry.py` 注册四个工具、每轮上下文和三个 after_tool Hook，并导出初始化函数 `prepare` 以及 `/compass status` 用的 `command_definitions`、`dispatch`。
- `extensions/compass/adapters/`（第二层）：按扩展点分包，把 iCode 的对象转换成 Compass 的格式后调用核心实现。
- `extensions/compass/implementation/`：Compass 核心实现，不依赖 iCode；内部采用相对 import，不注册全局 `compass` 别名，不改 `sys.path`。
- `shortcuts/compass.md`：现有文本命令原文。
- `extensions/compass/source-map.json`：开发源码与打包文件的逐文件摘要，便于核对。

需求解析、维护门槛、Claim/Evidence、Prompt、Brief 渲染、预算、review、失败记录和交付策略沿用当前实现。包含 0046 的阅读说明迁入 system prompt 和可见版本头移除。没有新增解题算法或重新设计数据库。 0047 调整了 review：普通维护之后再做一次收尾维护，专门复查仍带 `!`、`?` 的需求及其过期 Claim（校验规则不变，只能补记已有证据）；返回结果改为一份有上限的未解决清单 `open_items`（原因和下一步），要求主 Agent 逐条解决或在最终回答里写明编号和理由；完整比对记录改为按需用 `inspect_compass_brief(["contract_review"])` 查看；每次 review 在会话状态里记一行统计（`reviews`）。 0048 修正了命令归类：只往临时目录写文件（`/tmp` 或本条命令里 `mktemp` 得到的目录）并运行程序的命令记为检查，不再记为修改；“先改代码、最后一行跑检查”的多行命令拆成两条证据（修改在前、检查在后）；`set -e` 脚本成功时，其中每条单独的测试命令都算通过。同一条命令里写完又删掉的临时测试文件不算修改；`git commit` 的提交说明按文字处理，不会因为里面的箭头或 touch 之类的词被当成写文件。在开启 pipefail 的 shell 里，`gofmt -w x && go test … | tail && echo ok` 这类 `&&` 串成功时，其中的测试算通过（中间出现 `;`、`set`、`export` 等则不算）。归类仍由代码完成，不调用模型。 0049 把 inspect 改成通用的“查历史记录”工具：说明文字不再限制为“有冲突时才查”；`failure_review` 等关键词可以和编号一起传；传文件路径返回提到该文件的证据；传一句话时在所有记录过的 Claim、需求和证据里搜索，模型只负责挑出相关编号并给一句检索说明，展示的内容全部来自账本，模型不可用时退回关键词匹配；一句话提问最多返回 5 条匹配；返回超过 12000 字时列出未展示的编号；每次查询在会话状态里记一行统计（`inspections`）。按编号和路径查询不调用模型，任何查询都不改账本、不触发维护。 0050 让收尾维护在一轮结束时也自动运行：Agent 在最后一次 review 之后又改了代码并重新检查、或者根本没调用 review 时，一轮结束后由插件自己复查过期 Claim。只有同时满足“有带标记的需求背后存在过期 Claim”和“最后一次修改之后记录过上一次收尾维护没见过的检查”才调用模型，否则不产生调用；和 review 处在同一状态时复用结果，不重复调用；这一轮的普通维护失败时不运行。结果只进入保存的 Brief 和下一轮，不会让 Agent 多跑一步；每次运行在会话状态里记一行统计（`turn_closings`）。 0052 把“检查后又改过代码”单独标成 `~`：需求原来有测试支撑、后来改了代码导致这条测试结论过期时，Brief、Review 未决清单和收尾复查里都显示 `~`，不再和“没有任何可用依据”的 `!` 混在一起。重新在最终代码上跑一次那个测试，就能把它恢复。判定规则、过期规则和校验都没有改。 0055 把 Claim 的状态改成只进不退：Claim 只会从活跃变成过期，过期的不会再被激活。代码改动让一条观察过期时，它立刻退出活跃名单，之后即使重跑通过，也只新增一条 Claim，不改旧的（`augment` 不再能清除过期）。新 Claim 和旧 Claim 冲突时，旧的过期、新的留下；同一次维护里新建的两条 Claim 互相冲突时，两条都保留并标为冲突。需求只关联活跃的 Claim：过期的关联被删除，新 Claim 要在维护时重新判断相关才绑定，不会从被取代的 Claim 自动继承（合并例外，合并出的 Claim 继承来源的关联）。需求会记住自己失去的过期 Claim（`expired_ids`），直到有同样强或更强的新依据绑定上来；`~` 标记、Review 未决清单和收尾复查都据此工作，按需求编号查询时也会列出。旧会话里仍处于活跃的过期 Claim，在恢复时按新规则转为过期。 0056 调整了 review 返回的未决清单 `open_items`：review 仍然先做一次普通维护补上没处理的记录，再对仍带 `!`、`~`、`?` 的需求做一次针对性维护更新状态；状态更新完以后，多一次很小的模型调用，为每条仍带标记的需求写一句简短说明（为什么还是这个标记）。清单里每行只有需求编号、标记和这句说明，不再附带 Claim、证据和命令；模型不可用或调用失败时，用代码给出的固定说明代替。清单最后是一条软提醒：建议 Agent 逐条进一步探查，不探查就在最终回答里写明编号和原因，确保没有遗漏。同一账本状态下说明只写一次，重复 review 不重复调用；一轮结束时的自动收尾维护不写说明。每次 review 的统计行多一个 `explained`（模型写了几条说明）。 0057 调整了每轮附带的扩展说明：开头先用两段话说明 Compass Brief 是什么（会话里随工作一起维护的一份记录，包括从用户原话整理出的目标、需求和约束，记录下来的证据，以及由证据归纳、关联到需求的 Claim；Brief 是这份记录的摘要，需求上的标记表示依据强弱）和它的作用（提醒需求和已经确认的事实，避免重复检查，发现没有检查覆盖的需求和已经过期的检查；只是备忘和复查提醒，不判定完成与否，也不阻止工作），然后才是原有的工具用法。文字每轮相同，不影响提示缓存。 0058 去掉了 `~` 标记：需求原来有测试支撑、后来改了代码导致那条测试结论过期，又没有新的依据时，和其他没有可用依据的需求一样显示 `!`；为什么是 `!` 由 review 里的简短说明交代（检查在最后一次修改之前）。图例、review 说明、工具说明和每轮附带的说明都只剩 `!` 和 `?`。需求仍然记住失去的过期 Claim（`expired_ids`），供收尾复查和未决清单使用；过期规则本身不变。 0059 把 review 结尾从软提醒改成要求补检查：未决清单每一行除了「为什么」，还多一句「要跑什么检查」（`check`，和说明由同一次小模型调用写出，失败时用代码给出的固定句子）。说明要求 Agent 对每一项在最终代码上跑这个检查，然后再调用一次 review 让标记更新；只有检查在这里跑不了，或者 `?` 只是因为新功能没有仓库原有测试时，才可以留下，并在最终回答里写明编号和原因。工具说明、review 提醒和每轮附带的说明都改成同样的要求。 0060 减少了 brief 的次数：原来只要出现测试结果或报错，维护间隔就缩短到 8 步，Agent 经常跑测试，实际上一直是每 8 步维护一次、发一次 Brief（tomlkit 那一轮 139 次工具调用里维护 40 次、发 Brief 17 次）。现在测试结果和报错也和其他记录一样等满 24 步；还没维护过时出现的测试结果仍会立即处理；工具调用后自动检查测试结果的那条捷径也改为等满 24 步；主动调用更新或 review 时，仍会先把没处理的记录全部补上。 0061 限制了重复 review：和上一次 review 相比有了新记录、但 `!` 和 `?` 标记完全没变时，未决清单沿用上一次的说明（不再调用模型写说明），并告诉 Agent 不要再为这些项调用 review，直接在最终回答里写明每个编号和留下的原因。没有任何新记录时重复调用 review，仍返回同样的结果。每次 review 的统计行多一个 `unchanged`。（tomlkit 那一轮 Agent 调了 5 次 review，9 个标记一次都没变。） 0062 调整了维护提示词：测试运行通过的结论，要关联到它的测试所覆盖的每一条需求，而不是只关联一条，即使结论写的是「整个测试集通过」；某条需求既有相关的测试结论、又有一次性脚本或读代码的结论时，测试结论也要关联上，不能只留下较弱的那条。收尾维护的说明也这样要求。（tomlkit 重跑那一轮，两条测试通过的结论只关联了 R2 和 R8，其他 6 条需求只靠一次性脚本，显示 `!`。）

运行包不包含 `provenance.json`，启动不再依赖源码校验清单。源码一致性在开发构建和测试阶段检查；业务历史仍按原有格式保存和恢复。

原闲置 OpenRouter 专用配置及直连客户端已删除。插件维护调用使用宿主传入的模型配置，经 `adapters/model.py` 的 `SelectedModel` 适配；本次不改变该调用逻辑，仍可使用宿主配置的 OpenRouter 模型。

## YAML 可以管理哪些能力

| 用途 | 清单如何配置 | 生效条件 |
| --- | --- | --- |
| 日常使用 | 选择 `group/daily`，为 `daily_agent` 指定已有的 agent。该组提供文本命令，并把 Compass 扩展绑定给这个 agent。 | 由支持组装配的宿主在用户确认后应用。不会修改全局默认 agent。 |
| 无头评测 | 选择可选项 `agent/compass-eval`，在 `eval_model` 选择已有的宿主模型。评测 profile 保留 iCode 0.37 Code 的指令、工具、子 agent、压缩和审批设置。 | 宿主须支持绑定，并提供 Code 原有的内置工具和子 agent。仅此项需要选择评测模型。 |
| 模型与凭据 | 清单使用宿主模型引用。提供方、模型 ID、凭据和调用参数继续来自所选 profile。 | 包不发布另一份模型或密钥，不切换用户的默认模型。 |

当前 iCode 0.37 的原生评测入口仍可用已有的 `--prepare-only` 流程准备 profile，并在 `icode run` 时用 `-m` 选择模型；它不会读取上述拟议的包绑定。作者包里的 agent 文件保留这版 Code 的设置，裸文件本身没有绑定扩展。两条路径的配置一致性由回归测试核对。

**`hooks/compass.yaml` 为什么不是 iCode 原生声明式 Hook？** 它是 Compass 的扩展点定义，写的是进程内要调用的 Python 函数，manifest 里没有把它声明成 `hook/` 组件。原生声明式 `after_tool_call` 可以把工具参数、结果文本、会话和调用 ID 发给独立进程。该进程拿不到当前进程内的 Compass 会话对象和维护锁，也不能观察下一次主模型请求里到底有没有完整 Brief。重复注册会造成两条采集路径。采集、维护以及交付确认继续复用同一个扩展会话。通过 YAML 选择扩展不会替代下面说明的宿主初始化步骤。

## iCode 适配代码按职责查找

在 `extensions/compass/adapters/` 下，按扩展点分包，与 `implementation/` 并列。每个包只负责接住 iCode 的调用、转换成 Compass 的格式，再调用 `implementation/` 里的核心实现；调用哪个函数由插件根目录里该扩展点文件夹下的 `compass.yaml` 决定，`registry.py` 是唯一注册的地方。

| 位置 | 扩展点 | 第一层文件 | 负责的工作 |
| --- | --- | --- | --- |
| `tools.py` | tools | `tools/compass.yaml` | 四个工具：参数 → Gate 的查询、需求更新、维护和审查 |
| `hooks.py` | hooks | `hooks/compass.yaml` | 三个 after_tool：工具结果 → 证据，到期维护，tool 模式附加 Brief |
| `context.py` | contexts | `contexts/compass.yaml` | 每轮工具说明；用户原文 → 任务输入（过滤 `/compass` 管理指令） |
| `session/` | lifecycle | `lifecycle/compass.yaml` | `prepare`：主 Agent 构建时创建运行实例，把关闭交给 iCode（重建、会话关闭或构建失败时调用）；同一目录还放实例的登记与查找、主会话判断、共享的输入审计、配置、存储和诊断 |
| `model.py` | model | `model/compass.yaml` | 用宿主模型配置完成维护调用 |
| `middleware/` | middleware | `middleware/compass.yaml` | 请求前投递 Brief 并核对送达（`delivery.py`）、采集模型回复（`capture.py`） |
| `ui/` | ui | `ui/compass.yaml` | `/compass status` 状态弹窗和界面命令 |
| `shortcuts/compass.md` | — | — | 文本命令模板，构建时复制到插件根目录 |

`credentials.py` 和 `migrate.py` 是可单独运行的命令模块，保留原有启动路径。`credentials.key_file_template` 生成的密钥命令按文件路径启动助手（`python -I <credentials.py 的绝对路径> <密钥文件>`），因此在源码和插件包里都能运行，也不会为读取密钥而加载整个插件；以前写成 `python -I -m compass.adapters.icode.credentials` 的配置，在装有 `compass` 源码包的环境里仍可用。只给测试用的独立评测后端（原 `headless/`）已移到开发仓库的测试目录，不再随插件发布。成员目录按 Compass 实现职责组织。指导文档 §4.1 定义包级组件目录，§4.2 定义 manifest 的声明方式。

## 可以加载文件，不等于宿主已自动接通

指导文档标明 Plugin / Bundle 是待实现设计；当前 iCode 0.37 的普通 Extension API 只公开工具、context 和工具 hooks，没有自动调用本包 `prepare` 的契约，也没有供本包注册 TUI 弹窗的通用入口。

因此这是**作者包和适配验证版本**，不是已经在官方 Plugin 安装器中端到端验收的发布版。`x-compass-integration` 只是说明性元数据，不会执行初始化。不要把 manifest 声明或源码导入成功当作自动维护/交付已启用。

宿主集成方需在主 agent 装配时：

1. 加载本组件的 `extension`，按实际绑定的扩展 ID 装配工具、contexts 和 hooks。
2. 调用同一模块的 `await prepare(model, extensions, prepared, report_usage, origin, extension_id=resolved_id)`。
3. 将返回的 ContextProvider 加入主 agent；它负责回复采集、system instructions 和既有 Brief 中间件注册。`prepared` 继续负责关闭资源，不能只注册工具而漏掉该步骤。
4. 若提供 `/compass status` 弹窗，从本组件入口取 `command_definitions` 和 `dispatch`（清单中 `ui` 指向 `adapters.icode.ui.command`）。shortcut 本身不注册弹窗。

`prepare` 是 Compass 的集成接口，不是声称已存在的 iCode Bundle 回调。本包不会 monkey-patch builder、扫描其他会话或改宿主环境。两个交付模式仍由现有 `compass.json` 的 `delivery_mode` 控制。

## 状态和升级

数据使用宿主传入的 `session_data_dir`，不写只读插件目录。扩展身份从 `compass` 变为包限定身份后，宿主可能分配新目录；这不代表旧数据被删除或自动搬迁。继续旧会话前，应由宿主明确提供原目录或完成经确认的数据迁移。本版本不自动复制、重命名或删除旧历史。

保留现有用户级 `compass.json` 配置读取方式。单独绑定模型、全局/工作目录配置隔离和新数据库设计均不在本次整理范围内。

## 兼容与使用边界

使用宿主已具备的 Python 3.14 及 iCode 0.37 依赖；不自动安装依赖。adapter 仍有 iCode 内部类型依赖，需按实际宿主版本验收。TUI 和原生无头模式需走同一初始化入口。

包不含凭据、会话数据、实验日志、官方验证材料、隐藏测试或安装补丁。版权声明保留在各源文件内；本预览包不额外授予源文件之外的许可。
