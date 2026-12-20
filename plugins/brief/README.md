# Brief 0090 · iCode 目录扩展

适配 iCode 0.39.0 的 main 快照 `f2edd1df`。直接使用 Python 扩展加载器，无需修改宿主、安装额外的 Brief 包或注册 TUI 命令。部分实现仍引用 iCode 内部 Python 类型，升级 iCode 后请重新验证。

## 需求状态更新

同一批改动后，若新 Claim 记录了同一测试文件的完整通过结果，Brief 会在发布前将它关联回受影响的需求，并用当前断言逐项复核。没有可信的新验证或复核失败时，旧结论仍会过期。

When a new Claim records a complete rerun of the same test file after edits, Brief links the run back to affected requirements and checks each verdict against the current assertions before publishing. Without valid new support, earlier conclusions can still expire.

一条 Claim 可以关联多项相关需求。模型要逐项说明依据，单靠整套测试通过的数量不能关闭需求。能确认只改了一条命名测试的断言时，仅重新检查引用该测试的需求。提交后又修改文件时，工作区干净的结论也会过期。改动范围不明确时，可能需要重新验证多项需求。

A Claim can support several related requirements. Each verdict has its own cited evidence and checked cases. An isolated assertion edit reopens its dependent requirements. A later workspace change also invalidates a clean-tree observation. Changes with unknown scope can require broader verification.

### 何时更新需求状态

默认只有 `review_brief()` 会评估需求和约束。过程中仍然提取需求、收集证据、维护 Claim 和关联关系、更新 Brief。此模式下 Brief 的需求行不显示状态标记，Claim 关联仍随证据即时更新；各项需求的状态由 `review_brief()` 的返回给出，其中 `requirement_statuses` 按状态列出需求编号，`open_items` 列出未达标的条目、原因和应执行的检查。改动代码或补验后，请再次调用 `review_brief()`。变更任务要求时会清除旧要求的结论。

如需恢复过程中的自动评估，在 iCode 配置目录的 `brief.json` 中加入以下字段，保留原有配置，然后重启 iCode。删除该字段或设为 `false` 可恢复默认行为。

```json
{"auto_update_requirement_status": true}
```

Only `review_brief()` updates requirement and constraint verdicts by default. Evidence collection, Claim maintenance and Brief refreshes continue between reviews. In this mode the Brief shows no status marker on a requirement line, while Claim links still follow the evidence at once; the status of each requirement is in the `review_brief()` result, where `requirement_statuses` lists the IDs by status and `open_items` lists what is still open, why, and the check to run. Run another review after edits or checks. Set `auto_update_requirement_status` to `true` in `brief.json` and restart iCode to enable automatic verdicts.

## 已知限制

以下情形当前版本暂不支持：相应的改动或行为不会反映到 Claim 和需求状态中，评审可能给出过时的结论。

- **未识别的命令行写入。** 能识别为改动的有：编辑类工具、`sed -i`、`cp`、`mv`、`rm`、重定向到带扩展名的文件、带具体文件名的 `git checkout` 或 `git restore`、`git apply`。整树的 Git 操作（`git reset --hard`、`git stash`、`git checkout -- .`、`git merge`、`git rebase` 等）、格式化与代码生成工具（`ruff format`、`black`、`prettier --write` 等）以及 `perl -pi`、`tee`、`dd` 不会记为改动。
- **子代理、MCP 工具与技能。** 它们的读取、测试和文件修改不进入记录。Brief 的工具只在主会话中可用，无需为子代理启用 `brief`。
- **间接依赖的改动。** Claim 的依赖范围列有源文件时，对范围之外的源文件的修改不会使该 Claim 失效，被这些源文件导入的模块也在此列。
- **会话回滚。** 回滚会话后，回滚点之后的记录和已撤销的用户请求仍然保留。回滚后请新开会话。

出现前三种情形时，请在最后一次改动之后重新运行相关测试，再调用 `review_brief()`。

## 安装与使用

1. 退出 iCode。配置目录通常是 macOS/Linux 的 `~/.chrys` 或 Windows 的 `%APPDATA%/chrys`。扩展使用你的进程权限，只安装可信代码。
2. 确保没有同名的 `brief.py`、目录或已安装的 `chrys.extensions` 入口。多个同名来源会冲突。保留旧版备份时放在扩展搜索目录外。
3. 把 ZIP 解压到配置目录下的 `extensions/`。确认只有一层 `extensions/brief/__init__.py`。重启 iCode，在目标 Agent 的 Tools → Extensions 勾选 `brief` 并保存。也可以在 Agent YAML 顶层的 `extensions` 列表中追加 `brief`，保留已有条目。
4. 在新会话中确认工具列表包含 `inspect_brief`、`update_brief_requirements`、`update_brief` 和 `review_brief`。主会话沿用 0077 的需求提取和工具结果确认方式。Brief 通过下一次模型请求的上下文投递，独立版固定采用 injection，不改写工具返回值。

## 模型与时机

- 需求提取、Claim 维护、短检查、逐项评估和记录搜索都可使用 0076 的模型调用方式。插件读取 iCode 用户配置中选定的模型，通过 iCode 的客户端单独发送维护请求。默认输出上限为 16,384 token，沿用 0076 对 OpenRouter 和 DeepSeek 关闭推理的设置。OpenAI 兼容端点的请求带 `temperature=0` 和 JSON 模式；端点拒绝该请求时，改用模型配置自身的选项重发一次，此后不再附带这两项。Anthropic 配置不发送 `temperature`、`response_format` 和 `thinking`，仅由提示词要求返回 JSON 对象。
- 默认按用户设置 `model.profile.active` 查找模型。能解析时，只有模型提供方与模型 ID 均匹配当前回调才发出维护请求。命令行或会话临时切换导致不匹配时，自动选择的配置会拒绝发送。iCode 回调不提供端点或配置 ID，若多个配置共用模型 ID，请显式指定。没有可解析的活动配置时保留 0077 的回调兼容路径，此时仍受宿主回调限制。
- 如需指定，请在配置目录的 `extension-data/brief/maintenance-profile.txt` 中只写已有 `models/<id>.yaml` 的文件名（去掉扩展名，仅字母、数字、下划线或连字符）。此选择覆盖自动选择，适用于全部长短请求。不要填密钥。重启生效，移走该文件后重启恢复默认。维护可能将需求、代码和工具输出发送给配置所指的服务，直接调用单独计费，不计入宿主回调统计。
- 模型观察回调只排队和投递。普通工具回调处理前一次已经确认的结果，可能多等一次工具调用。维护超时后保留目标证据序号，后续长回调可以续做。自动维护失败或超时后暂停重试，间隔从 1 分钟起逐次加倍，最长 15 分钟；暂停期间仍记录工具结果，调用 `update_brief` 或 `review_brief` 可立即重试，成功后恢复自动维护。最后一次工具输出仍要等宿主确认，请在最后一项验证后调用 `review_brief`。直接回复且没有后续回调时，最后一批证据留待下回合处理。
- 出现 `next_action` 时先单独调用 `inspect_brief`，比较记录的范围和缺失条件。如果直接请求更新或复核，同一缺口会提示一次 `needs_inspect`。工具返回通过完整性检查后，下次模型请求才能确认这次查证。
- 0090：命令的退出码不能说明测试结果的运行（如 `pytest …; echo done`、`pytest … || true`）不再作为需求已满足的依据，无论输出如何；评审会提示直接运行该测试。直接运行、启用 pipefail 的管道以及用 `echo "EXIT=$?"` 打印状态的写法不受影响。需求评估调用失败（超时、服务出错、返回内容无效）时，`review_brief()` 的返回以 `assessment_error` 给出原因，该次评审不计为一次评估，也不计入“连续评审无进展”的判断；再次评审会重新评估（此前会沿用失败的结果，依据不变时不再重试）。
- 0089：默认模式（仅在评审时更新需求状态）下，Brief 的需求行不再显示状态标记，图例改为状态说明；`review_brief()` 的返回新增 `requirement_statuses`，按状态列出需求编号；Brief 超长缩短时，按最近一次评审的结论和其后的依据变化保留需求行。自动更新模式不变。
- 0088：维护请求的选项按模型提供方确定；自动维护失败后按递增间隔暂停重试；尚无任务输入的会话中，`update_brief` 返回缺少用户输入的说明，`review_brief` 返回 `skipped`；含 ß 等字符的输出不再使记录检索失败；评测启动器拒绝 iCode 不会读取的 `--config-dir`。
- 0079：上一版 Brief 显示已满足、这一版不再满足的需求，会在 Brief 开头列出，并按原因合并，例如“R1–R17 之前由 E-028 支持，E-034 改动了某个测试文件后需要重新验证”，同时给出可一次恢复它们的测试文件。原因相同或依赖同一条 Claim 的需求共用一次 `inspect_brief`，不再逐条提示。整套测试命令后面接了 `git add` 等命令时，仍按套件运行处理，测试名可从同一文件此前的单独运行中取回。
- 插件目录：`icode.plugin.yaml` 和 `tools/`、`hooks/`、`contexts/`、`runtime/`、`model/`、`ui/` 六个扩展点配置在顶层；`hooks/` 里同时有工具钩子（after_tool、on_tool_result）和模型钩子（before_model、after_model），`runtime/` 对应 iCode 的 `@extension.runtime`。代码在 `scripts/brief/` 下，其中 `adapters/` 对接 iCode，`implementation/` 是不依赖 iCode 的核心。当前 iCode 不读取 `icode.plugin.yaml`，加载的是插件根目录的 `__init__.py`：四个工具按 `tools/brief.yaml` 注册，用户输入捕获、`brief_tools` 上下文、工具钩子、模型钩子和运行时由该文件自行注册，并在其中触发维护；其余扩展点文件供实现了清单加载的宿主使用，加载时仍会校验。
- 0081：名称统一为 brief，逻辑不变。扩展目录由 `extensions/compass/` 改为 `extensions/brief/`，Agent 的 `extensions` 列表里写 `brief`；四个工具改名为 `inspect_brief`、`update_brief_requirements`、`update_brief`、`review_brief`；配置文件由 `compass.json` 改为 `brief.json`，数据目录由 `extension-data/compass/` 改为 `extension-data/brief/`。从旧版升级时删除旧的 `extensions/compass/`，并按新名字改 Agent 配置、配置文件名和 `maintenance-profile.txt` 的位置。旧会话在 `extension-data/compass/` 下的记录不会被读取，Brief 从空开始。
- 0084 只使用当前有效的验证建议。查阅时区分独立启动与重复执行。若自建测试的断言与需求冲突，先检查实现和无依赖场景，修复后复验。同一缺口反复出现时，说明具体阻塞原因，避免换名重测。
- 0083：仅操作 Git 索引且能完整识别写入范围时，保留与索引无关的测试证据。对独立性要求，模型会看到两次启动之间的断言，以区分首次按需启动和重复启动。若复核返回 needs_inspect，按提示单独查阅后应再次调用 review_brief。只有实际完成复核才会清除续查提醒。未解决的维护操作仍会阻止 review_ready。
- 0082：最终复核会核对因缺少更新观察而被拒的仓库状态停用请求。如果旧结论已经过期、无活动依赖，原替代提案又被后续结论替代，所有受影响的仓库要求都已用更新的同目录、同分支提交和干净工作区证据确认，复核会将旧请求标为已失效并保留原拒绝记录。其余未解决操作仍会阻止复核完成。
- `review_ready` 表示复核已生成。请同时看 `assessment` 和 `open_items`，有 `partial` 或 `unverified` 时仍要处理。提交后可用 `git status --short --branch && git log --oneline -1` 确认同仓库、同分支、干净工作区和提交号。行为需求仍需测试。
- 要使用界面快捷指令，将扩展里的 `shortcuts/brief.md` 放到配置目录的 `shortcuts/brief.md`，保留同名文件中的自定义内容备份。选择已启用 Brief 的 Agent。输入 `/brief status` 并回车，在快捷指令展开后再回车发送。当前 iCode 的 Textual 界面会打开原来的只读弹窗。可切换需求、约束、Claim 和证据页，选中条目按 Enter 查看详情，按 Esc 返回。点击 Brief & History 可以查看历史。状态统计只反映账本，未评估项显示为 unassessed。
- 快捷指令经过主模型，可能产生费用。状态弹窗读取当前快照，不触发维护模型，不处理排队的证据。弹窗中的更新按钮停用，关闭后可用 `/brief update brief` 请求维护。无弹窗环境返回文本状态。`/brief check` 和 `/brief check R10` 保持可用。

```sh
uv run python -I ~/.chrys/extensions/brief/status.py /absolute/path/to/session
```

停用时取消勾选并重启。会话下的 `extension-data/brief/` 和用户模型配置均可保留。

## English

In 0090, a run whose command status says nothing about its tests (`pytest …; echo done`, `pytest … || true`) no longer supports a met status, whatever it printed; the review asks for the test to be run directly. A direct run, a pipeline under pipefail and a run that prints its status with `echo "EXIT=$?"` count as before. When the requirement assessment call fails (timeout, provider error, invalid reply), the `review_brief()` result names the cause in `assessment_error` and that review counts neither as an assessment nor as a round without progress: the next review assesses again, where it used to reuse the failed result while the ledger and the evidence stayed the same.

In 0089, with statuses updated on review only (the default), the Brief shows no status marker on requirement lines and replaces the marker legend with a note on where statuses come from; the `review_brief()` result adds `requirement_statuses`, the requirement IDs by status; and a shortened Brief keeps the requirement lines the last review left open or whose basis changed since. Automatic mode is unchanged.

In 0088, maintenance request options follow the model provider, a failed automatic maintenance attempt holds off the next one for a growing interval, `update_brief` and `review_brief` answer in a session that has captured no task text yet, record retrieval keeps output lines that contain ß or a ligature, and the evaluation launcher rejects a `--config-dir` that iCode would not read.

In 0084, current assessments guide inspection, updates and review. Distinguish a missing independent check from a contradictory test expectation. Reuse matching evidence, trace the implementation and verify a fix against the same failing case. Report unresolved gaps instead of repeating equivalent checks.

In 0083, verified Git index maintenance preserves unrelated test evidence. Isolation assessments compare ordered assertions and distinguish first use of a dependency from reactivation. After a review requests an inspection, look up the requested records alone and call review_brief again. The reminder clears when a review runs. Independent unresolved maintenance still blocks review_ready.

In 0082, final review can retire an obsolete repository-state deactivation rejected for lack of a newer observation. The old claim must have expired without active dependents. A later successor must independently support every affected repository requirement with current evidence of a clean checkout and commit in the same directory and on the same branch. The original rejection remains in the audit history. Other unresolved operations still block review.

Tested against iCode 0.39.0 at `f2edd1df`. Extract the ZIP into `~/.chrys/extensions/` (Windows `%APPDATA%/chrys/extensions/`) so that `brief/__init__.py` sits directly below that directory. Install trusted code only. Avoid duplicate Python entry points or files named brief. Restart iCode and enable brief under the agent's Tools → Extensions. Recheck compatibility after host upgrades because some internal Python types are still used. iCode does not read `icode.plugin.yaml`: it loads the plugin root `__init__.py`, which registers the four tools listed in `tools/brief.yaml` and, in its own code, the user-input capture, the `brief_tools` context, the tool and model hooks and the runtime. The other extension-point files serve a host that loads the manifest; they are still validated at load.

All maintenance requests, including short checks, use the 0076 client path when the saved active profile matches the callback provider and model ID. Session overrides that mismatch the saved selection block this path. Without a resolvable saved profile, the limited callback path remains available. To select a specific endpoint, set `extension-data/brief/maintenance-profile.txt` in the user configuration directory to an existing model YAML ID and restart. This explicitly overrides automatic selection for all maintenance calls. These calls may send task and tool evidence to that provider, incur separate charges and are outside callback usage reporting.

Since 0081 every name is brief: install to `extensions/brief/`, list `brief` in the agent's `extensions`, and use `brief.json` and `extension-data/brief/`. The tools are `inspect_brief`, `update_brief_requirements`, `update_brief` and `review_brief`. Records an older version wrote under `extension-data/compass/` are not read.

Briefs arrive in model context. Ordinary tool callbacks process previously confirmed results. Interrupted work retains a retry cursor. After a failed or timed-out automatic maintenance attempt the next automatic one waits one minute, doubling up to fifteen; tool results are still recorded, and `update_brief` or `review_brief` retries at once. Maintenance requests send `temperature=0` and JSON mode to OpenAI-compatible endpoints and fall back to the profile's own options when the endpoint refuses them; Anthropic profiles are sent without `temperature`, `response_format` and `thinking`. A text-only finish can leave the last batch for the next turn. Since 0079 a Brief lists, grouped by cause, the requirements that the previous Brief showed as met and that lost their support, with the test files whose rerun can restore them; requirements that share a cause or a Claim share one inspection. A suite run followed by `git add` in the same command still counts as a suite run. Follow a suggested inspection before choosing another tool. Skipping it can return `needs_inspect` once for that gap. Call `review_brief` after the last check. A `review_ready` report may still list open requirements. Git status and HEAD can support a commit on the same branch. Behaviour still needs a passing test. The read-only command above accepts the session directory containing `extension-data/`. Copy the bundled shortcuts/brief.md into the iCode configuration shortcuts directory. Submit /brief status after shortcut expansion to open the read-only dialog in the iCode Textual interface. This uses a chat turn and can incur main model charges. Other frontends receive a text summary. Use /brief update brief separately for maintenance.

### Known limitations

Not supported in this version: the changes below do not reach Claims or requirement statuses, so a review can return an outdated status.

- **Shell writes that are not recognized.** Recognized as changes: the edit tools, `sed -i`, `cp`, `mv`, `rm`, a redirection to a file with an extension, `git checkout` or `git restore` of named files, and `git apply`. Not recorded as changes: whole-tree Git operations (`git reset --hard`, `git stash`, `git checkout -- .`, `git merge`, `git rebase` and the like), formatters and code generators (`ruff format`, `black`, `prettier --write` and the like), and `perl -pi`, `tee`, `dd`.
- **Sub-agents, MCP tools and skills.** What they read, test or write is not recorded. The Brief tools work in the main session only; do not enable `brief` for a sub-agent.
- **Indirect dependencies.** When a Claim's dependency files include source files, a change to a source file outside them does not expire the Claim, a module those files import included.
- **Session rollback.** After a rollback the records made after the rollback point and the withdrawn user requests remain. Start a new session after rolling back.

In the first three cases, rerun the relevant tests after the last change, then call `review_brief()`.
