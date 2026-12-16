# Compass 2026-12-09 审查与 DeepSWE 验证

本次最初检查插件升级后是否保持证据、Claim 和需求支撑的一致性，并用真实 DeepSWE 任务验证日常 TUI 中的采集、维护与交付。历史审查范围为 `76440e26...143245c0`，共 18 个提交，当时没有修改产品实现。随后按用户确认的方案，在 `codex/compass-main-20261124-jy` 分支实现下述显式需求核验；后文的历史缺陷报告仍按当时版本保留。


### 会话 5936986322e8：部分维护阻断了需求核验

目标是让显式 review 基于已提交的有效账本核验全部需求，同时保留未完成维护的告警。实际三次 review 均返回 maintenance_error=partial_delta、pending_evidence_steps=0、requirements_reviewed=0；加载版本已包含新逻辑和无 Review 行的 Brief 格式，因此不是运行了旧版本。

根因是 review_brief 在普通/收尾维护之后使用 not error 作为需求核验条件。partial_delta 表示部分操作被拒绝、其余已提交，却被这个条件当作整步核验的阻断条件。此次拒绝包括：用 stated Claim 替代 observation、用并不更新的观察失效旧 Claim、引用维护窗口外的 E-045、重复失效已 inactive 的 C-001。拒绝本身仍保留；这次只修复它们不应阻断对已提交账本的独立核验。

修复后允许空错误或 partial_delta 进入需求核验；真正的维护错误、收尾异常和未处理观察仍然阻断。返回仍为 review_incomplete 并保留 maintenance_error 和待处理记录，不能把需求核验完成误报成维护全部成功。当时未改普通维护的覆盖行为；随后会话 26b137fa91b3 暴露了该行为的问题，修正见下节。

验证：同一 gate 回归测试在修复前正常路径通过、partial_delta 路径失败（核验数 0，预期 13），修复后覆盖普通维护与收尾维护两种来源，以及真实错误/未处理观察的阻断。另对真实最终账本副本调用完整 review_brief 入口，控制维护响应为 partial_delta、模型响应为测试固定值：22 条需求分 4 次调用完成核验，Claim 和拒绝记录不变，Brief 不带解释，原会话未修改。[会话诊断与受控回放结果](evidence/requirement-review/session-5936986322e8.json)。这验证入口控制流，不是一次真实模型语义核验。

复现测试：从仓库根目录运行 `uv run pytest tests/integration/compass/test_requirement_review.py::test_gate_queues_final_verdicts_and_reuses_only_identical_input -n0`。

本次解题还存在独立的实验污染：会话第 47 条消息的 zsh 调用，从旧实验 vulture/project 复制了实现和测试到 vulture-compare/a。因此不能把这次任务结果当作独立求解或 A/B 效果对照；普通目录未配置文件访问隔离。此问题不影响上述 Compass 入口缺陷的复现。


### 会话 26b137fa91b3：普通维护保留未受影响的核验状态（2026-12-10）

第二次显式核验在 revision 20 完成全部 22 项（11 项无标记、11 项仍待核验）。随后新增测试证据 E-107、Claim C-029，普通维护在 revision 22 将全部 coverage 重算为 21 项 new_test、1 项 repo，旧核验解释全部清空。聊天历史显示已交付的 revision 20，status 显示 revision 22，所以出现两处标记不同。R1 的 C-026/C-027 关联并未变化，却也被覆盖。

修正位于 ClaimStore.commit：完成关联投影后，与提交前的核验结果比较。关联和过期关联相同、关联 Claim 及其传递支撑 Claim 内容/证据/活跃状态均未变化时，保留原 level 和 reason；其余项沿用普通投影。证据记录按追加方式保存，因此向 Claim 增添证据会改变其 evidence_refs，纳入同一比较。显式替换需求不复用旧结果。该规则不新增模型调用，也不将核验解释加入 Brief。

针对性回归测试覆盖空维护、无关新 Claim、重复关联同一证据、新证据增补、关联新增、代码修改导致依据过期、需求替换，以及直接关联不变但下层支撑 Claim 更新。原“普通维护覆盖”的测试已改成保留断言；修复前该断言失败，修复后通过。测试见 [test_review_retention.py](../../../../tests/integration/compass/test_review_retention.py)。

这次变更不恢复已被覆盖的历史状态，也不修改原会话；旧会话需再次执行显式 review 获得有效核验结果。新增证据关联到某项时，该项仍可能暂时回到普通覆盖等级，直至下一次显式核验。

## `-jy` 分支：显式需求核验

目标是在最终 review 中，根据需求及其关联的有效 Claim、Evidence 判断需求状态，直接写回 `coverage.level` 和解释，并让后续 Brief 显示这个结果。入口为 `review_compass_brief()`：原有普通维护 → 原有收尾维护 → 全部 R/K 状态核验 → 统一写回 → 通过原有路径交付 Brief。核验覆盖已经无标记的需求，不只覆盖 `!/?`；过期 Claim 不参与输入。

Claim 内容、grounding 和关联规则沿用原逻辑；普通维护的 `ClaimStore.commit()` 现在逐项保留依据未变的核验结果。新写回接口只更新 coverage 的 level、reason，并推进版本、刷新 Brief 和相应提醒。读取 Brief、恢复会话保留仍有效的核验结果；关联依据失效则重新投影受影响项。后续普通维护仅重算关联或支撑依据发生变化的项；显式替换需求时清除旧结果。一轮结束时的自动收尾维护没有增加这次状态核验。

Prompt 只允许空、`!`、`?`：空表示当前记录充分支持完整需求；`?` 表示已有部分支持但存在具体未核验条件；`!` 表示没有可用支持或存在明确未满足的记录，解释需区分二者。不能因为测试是新写的就降级，也不能因为有一组测试通过就认定所有条款通过。模型返回每个 ID 一次及最多 600 字符的解释；未知、遗漏、重复 ID、非法状态和不完整输出均拒绝提交。

每条完整 Requirement 及其关联 Claim 构成一组，同批 Evidence 去重。输入按 UTF-8 字节数保守限额，结合模型配置的上下文窗口、输出上限、协议余量分批；发送前再次检查实际请求，包括格式重试增加的内容。不是精确 token 计数。所有批次成功且输入未变后才统一写回；单组超限、超出批数/总时限或任一批失败时保留原状态。核验不静默截断输入。Brief 只更新状态标记，不展示逐条 Review 解释，仍受原有交付预算约束。完整解释留在账本和按 ID 查询中；review 工具通过 open_items.groups 的 why/check 返回未决项解释与核验建议，沿用最多 8 组的限制。下方真实回放的 after.txt 保留当时输出，包含后来已移除的 Review 行。

### 真实账本回放

使用原会话 `329aad997fc7` 的最终账本副本、原有 DeepSeek Flash 配置，不重跑解题 Agent，也不修改原 session：22 条 R/K 分 4 批，最终 **7 条无标记、15 条 `?`**。Claim 内容未变，保存恢复后 coverage 和 Brief 均保持一致，原 session 文件 SHA-256 未变。

- [完整 Prompt 与输出约束](evidence/requirement-review/prompt.json)
- [完整分组输入](evidence/requirement-review/input.json)、[实际批次](evidence/requirement-review/batches.json)
- [真实模型返回及用量](evidence/requirement-review/calls.json)、[逐项状态与解释](evidence/requirement-review/verdicts.json)
- [核验前 Brief](evidence/requirement-review/before.txt)、[核验后 Brief](evidence/requirement-review/after.txt)、[恢复与原文件校验结果](evidence/requirement-review/summary.json)
- [可重放脚本](scripts/review-requirements.py)：`uv run python docs/compass/review/2026-12-09/scripts/review-requirements.py` 只预检；加 `--live` 才调用模型。可用 `--output` 指定新输出目录，避免覆盖现有证据。

第一轮模型错误地返回了 Schema 包装，校验拒绝，未更新状态。补充明确的实例示例后，四批均一次返回合法结果。失败原始响应保存在 [attempts/01](evidence/requirement-review/attempts/01/calls.json)，不能把该次计作成功核验。

含上述失败和独立反例，共 6 次模型响应，按此前演示的未缓存价格估算合计 US$0.00823426，低于 US$5 上限。各次输入/输出 token 及估算口径见 [用量记录](evidence/requirement-review/usage.json)，这不是供应商账单金额。

这不是正确性认证。原始记录中的 R4 被判无标记，但它没有收到随后独立复现的共享 import 反例。把已保存的反例作为独立验证输入补给 R4 后，同一核验逻辑将其判为 `!`，具体指出 `b.py` 没有随 `dep.py` 重扫。该证据是在原 session 结束后补入的，未伪装成原会话已有观察：[反例输入](evidence/requirement-review/counterexample/input.json)、[返回判断](evidence/requirement-review/counterexample/verdicts.json)。复现命令在上述脚本命令后增加 `--live --counterexample`。因此，状态判断仍受采集与关联完整性的限制；本轮没有改造采集或自动补跑缺失检查。

### 回归检查

新增测试覆盖全量 R/K、已无标记的需求、过期排除、共享证据去重、多批、64 条长需求、Unicode 输入、实际重试请求预算、非法输出、后批失败不部分写回、读取/恢复保留、关联依据过期、普通维护覆盖、交付、重复输入复用及调用期间输入变化。测试位于 [test_requirement_review.py](../../../../tests/integration/compass/test_requirement_review.py)。

最终 Smart Test：功能测试 **24 passed**（含 18 项本轮新增用例），架构检查 **67 passed、1 failed**，整体退出码 1。失败仅为目录术语扫描，指向既存 `check-vulture-result.py` 和 `vulture-result.json` 的数据字段；本轮脚本曾触发的参数拼写问题已修正。后两份历史材料未为通过扫描而改写。因此不能声称 Smart Test 全部通过；未运行全套测试。新增核验模块的 `ty check`、本轮文件的 Ruff 与格式检查、`git diff --check` 通过。

Ruff 针对本轮文件检查，插件沿用可移植包的相对 import，检查时排除宿主的 `TID252` 规则；没有把插件 import 改成依赖固定包名的绝对路径。

## 功能审查：1 项新增 P2

### 把仓库源码移到临时目录，漏记修改，旧测试支撑没有过期

此前 `pytest tests/test_main.py` 通过，形成 C-001 并关联 R1。随后执行：

```sh
mv src/main.py /tmp/main.py && pytest tests/test_other.py
```

该命令把源码移出了仓库，后面的另一组测试即使成功，也不能证明原结论仍适用于当前代码。当前实现却把整条命令归为 `test`，没有记录 `change`，因此旧 Claim 继续作为 R1 的有效测试支撑。

| 检查项 | 移到 `/tmp/main.py` | 对照：移到仓库内 `backup.py` |
| --- | --- | --- |
| 新证据分类 | `test` | `change` |
| C-001 是否退出 active | 否 | 是 |
| C-001 的 `needs_refresh` | `false` | `true` |
| R1 的支撑级别 | 仍为 `repo_test` | 降为 `none` |

根因在 [actions.py](../../../../plugins/compass/extensions/compass/implementation/evidence/actions.py:605)：新增 `_without_temp_writes()` 对 `mv` 和 `cp` 使用同一种目标路径判断，只看最后一个参数是否为临时路径，忽略 `mv` 同时删除源路径的效果。对同一命令，基线 `76440e26` 的分类器返回 `change`，当前返回 `test`，属于本次新增回归。

[插件说明](../../../../plugins/compass/README.md)中 0048 的目标是排除只写临时文件的检查；0055 要求代码改动使旧观察过期。把源码移出仓库不属于无影响的临时写入。建议对 `mv` 单独检查源路径和目标路径；源路径位于仓库时保留修改事实，再分别记录后续测试。

验收应同时覆盖：源码移到临时目录导致旧支撑过期；纯临时目录内移动不产生仓库修改；复制到临时目录不误判为删除源码。后续无关测试不能自动恢复已经过期的旧 Claim。

### 复现与数据

- [复现代码](scripts/reproduce.py)
- [实际输入和结果](evidence/results.json)
- [基线与当前分类器对照](evidence/baseline-comparison.json)

从仓库根目录执行 `uv run python docs/compass/review/2026-12-09/scripts/reproduce.py`。脚本提供合成工具返回，实际执行 `record_observation → ClaimStore.commit → snapshot_for_review`；不会移动真实文件，也不调用模型。输出中的 `evidence` 每行依次是序号、kind、action_class、deleted_files。输出同时包含缺陷案例与对照，退出成功仅表示脚本执行完成，判断以字段为准。

## 会话 329aad997fc7：临时验证导致 Claim 过度失效

目标是保留仍适用于当前代码的观察，同时让真正被后续代码修改影响的观察过期。此次只做诊断，未修改产品或用户会话。用户会话运行于 `iCode-brief-yisen-latest`，HEAD 同为 `143245c0`；失效逻辑与本工作区逐字节一致。时间以下使用多伦多当地时间（2026-12-09）。

22:12:29 的 revision 3 有 2 个 active Claim（C-004、C-005）；22:15:57 的 revision 4 有 10 个历史 Claim，但 active 为 0，全部 `needs_refresh=true`。这轮维护 `last_maintenance_ok=true`、错误为空、提交拒绝列表为空，说明没有发生维护调用失败；是提交中的确定性失效规则剔除了它们。22:17 后的 revision 5 又创建 C-011～C-014 四个 active Claim，旧 Claim 不会复活。

前几条失效有合理原因：C-001 引用创建 cache.py 的 E-015，随后该文件在 E-024 修改；C-002、C-003 引用 core.py 的早期修改，之后同文件继续修改。但第二轮中出现了 **[P2] 临时验证被当作候选代码变更，刚生成的有效观察立即过期**，不能把全部失效解释为正常现象。

| 检查项 | 实际结果 |
| --- | --- |
| C-009 是否引用最近一次完整测试 | 是，E-047：328 passed、1 skipped |
| E-049、E-050 是否修改任务仓库源码 | 命令中的显式写入在 `/tmp/vbig`、`/tmp/vunreach`，用于验证 |
| C-009 被哪些证据判为过期 | E-049、E-050 |
| C-006 是否引用最新验证 E-050 | 是，引用 E-029、E-030、E-050 |
| C-006 的“最新观察”被计算成哪个序号 | 29；E-030、E-050 被分类为 change，未计入观察时间 |
| 新建 C-006～C-010 的重放结果 | 五条全部被判过期，与持久状态一致 |

具体机制在 `claims/store.py::_claims_staled_by_changes`：它先以 `kind != change` 的证据计算最后观察时间；测试类 Claim 会被此后的任何可能改变候选仓库的 change 失效。`_could_change_test_candidate` 对 `opaque_write=true` 无条件保守返回 True。E-050 是在临时目录创建测试输入、运行并比较结果的 Python 脚本，却只有 `kind=change, files=[], opaque_write=true`；写入事实和验证结果合在一条证据里，验证结果失去了观察时间。E-049 的 `cd /tmp && rm -rf vbig` 又保留相对路径 `vbig`，失效判断用工具入口 cwd（项目目录）解析，误认为仓库内写入，没有跟随 shell 的 cd。

因此 C-009 在 E-047 测试成功后，被两个临时验证操作过期；C-006 即使引用了 E-050 的成功结果，也因该条是 change，把观察时间退回 E-029。这是分类、路径解析和时序规则共同导致的过度失效。真实代码修改仍应使旧观察过期，不能简单取消失效规则，也不能把所有 Python 脚本都认作无副作用。

建议由 Compass 的证据采集与 Claim 投影共同修复：区分验证动作中的写入和结果；保留可确定的临时写入范围及 shell 有效 cwd；在具有足够证据时使用验证完成的时间，而不是只因整条命令带写入就丢弃其观察。验收应覆盖本例的临时操作不误伤 E-047 测试观察，以及真正修改仓库源码仍使旧 Claim 过期。尚未实施。

证据：[冻结输入和完整 E-049/E-050 命令](evidence/session-329aad.json)、[离线重放](scripts/replay-session.py)、[重放结果](evidence/session-329aad-replay.json)。命令：`uv run python docs/compass/review/2026-12-09/scripts/replay-session.py`。重放直接调用现有失效函数，不执行记录中的 shell/Python 命令，不调用模型；数据保存了模型原始引用，避免使用已被追加过期原因后的 evidence_refs 倒推。

会话还出现过 Vulture 实现自身的 TypeError，后续已修复并重测；未发现模型 exchange 失败。另有本地配置警告：未知 `file_read_cache`、重复 Agent profile ID、会话注册 Hook 启动失败。这些与本次 Claim 全部失效的原因不同。

最终复核：22:18:52 回合以 `completed` 结束；revision 13 有 24 条历史 Claim、14 条 active（C-011～C-024），维护成功、错误为空。会话历史含 6 条 Compass 注入消息。后续维护恢复了 active 数量，但不消除 revision 4 的过度失效事实。

## 用户 Vulture 提交是否实际满足需求

对象为用户会话 `329aad997fc7` 的提交 `4687644`，不是独立实验提交 `acf173f`。检查未修改用户工作区。基础 CLI、缓存路径、构造参数、签名与设置失效、hash/meta/backup、缺失与损坏缓存回退等均有实现及会话内测试记录；这不能证明全部需求完成。

独立最小复现确认 R4 不完整：`a.py`、`b.py` 都包含 `import dep; dep.helper()`。首次缓存中 a.py 的 imports 是 `["dep"]`，b.py 却是 `[]`。修改 dep.py 后只重扫 a.py、dep.py，错误复用 b.py，违反“重扫所有传递导入者”。继续删除 a.py 后，缓存扫描错误报告 b.py 的 dep 和 dep.py 的 helper 未使用，全新扫描则没有任何报告。虽然删除文件已从缓存移除（R16 的字面操作有实现），剩余缓存结果与完整扫描不等价。

根因在用户提交的 `Vulture._scan_module_entry`：每个文件的 imports、used_names 通过对整个 Vulture 实例的全局集合做前后差集得到。第二个文件出现同名 import/使用时被去重，无法成为该文件独立缓存的一部分。每文件缓存必须保存该文件自己的完整事实，不能用全局集合的增量代替。

[复现脚本](scripts/check-vulture-result.py)与[结果](evidence/vulture-result.json)已保存。运行：`uv run python -B docs/compass/review/2026-12-09/scripts/check-vulture-result.py /Users/yiikou/WorkSpace/deepswe-eval/experiments/compass/demo-20261209/vulture/project`。脚本只导入提交实现，在临时目录创建三文件例子；不读取官方隐藏测试、不调用模型。不能把已有测试绿或 Requirement 的 `?` 当成该场景已解决。

K2 的跨平台并发保证也尚不能确认：无 fcntl 时退化为分别原子替换 cache、backup、meta 三个文件，源码没有跨文件事务互斥。已有六进程同平台 smoke check 不能证明所有平台及交错都安全；本轮未独立复现该并发边界，不与上述已复现缺陷混写。

## 规范与宿主接入审查

未发现新的确定性宿主接线回归或需要单独报告的非工具覆盖规范问题。上次发现的 bundle 测试导入、构建缓存监视、新生成凭据命令已更新。

仍需区分已有问题：旧 profile 中保存的 `python -I -m compass.adapters.icode.credentials ...` 不会自动迁移，升级后仍无法导入已删除的旧模块；修复新生成模板不等于修复旧配置。TUI 按固定 `compass` ID 查目录的问题也仍存在，但日常固定 ID 路径可用，且不是本次新增缺陷。

本次实测：插件接入测试 **5 passed**；分层和延迟导入架构检查 **238 passed**；wheel 构建成功，包内 `icode_compass_bundle` 与插件源目录逐文件一致。没有运行完整测试套件，不能据此宣称全部业务回归通过。

## DeepSWE 真实 TUI 验证

任务为 `httpx-streaming-json-iteration`，使用 DeepSeek Flash、启用 `extensions: [compass]`，通过 `uv run` 启动真实 TUI。工具子进程使用既有实验沙箱禁止网络访问，并限制历史答案与凭据读取；模型调用保留在受信任宿主进程。该边界不是完整的恶意代码容器隔离。

运行和验收材料集中在 [本次实验目录](/Users/yiikou/WorkSpace/deepswe-eval/experiments/compass/demo-20261209/)。正式 TUI 会话为 `0f74594cb3f5`。此前未禁网的无头尝试已中断并排除，不计作本次有效实验。

断网与历史文件访问预检通过，沙箱内原始响应测试 **106 passed**；Agent 新增测试 **115 passed**，随后模型模块测试 **946 passed**。但全套测试出现等待：沙箱拒绝 localhost 监听，而原仓库服务器夹具等待启动。这是本次实验环境的限制，不能算作补丁通过或失败。

用户要求换题后，已中断此回合（`turn.finished.end_reason: interrupted`），未执行官方隐藏测试，不宣称 DeepSWE 任务完成。正式回合保守估算 US$0.80791。已确认生成并交付 3 版 Brief；这证明插件链路运行，不能单凭此例证明效果提升。新任务按用户要求仅准备 Vulture 的干净项目目录和原始题目，入口见实验说明。

随后独立运行 Vulture 任务：会话 `c57ebe10cc82`，真实 TUI、BYPASS、Compass 开启、工具禁网，6 分 20 秒正常结束并提交 `acf173f`。费用保守估算 US$1.00266，17 次 Compass 维护模型 exchange 约 US$0.03400；保存 6 条注入消息，首条进入后续 62 次已准备请求，最后有 23 条 Claim、8 条 active。官方 Docker 禁网验收的原有测试实际 **298 passed**，新增测试 **24 passed**，但严格评分 **reward=0**：四个参数化测试的自动编号因新增配置项移动，旧精确名称不匹配，P2P 记为 291/295。未更改提交或修改官方评分；详细结果与原始报告见实验目录的 `vulture-run/validation/official/`。
