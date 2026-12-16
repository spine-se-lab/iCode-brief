# Brief 0084 · iCode 目录扩展

本分支在 iCode 0.39.0 中加入原生状态弹窗入口。插件仍可单独安装在原版宿主上。两种安装方式的命令行为见[宿主改动与验证](TUI-INTEGRATION.md)。

## 安装与使用

1. 退出 iCode。配置目录通常是 macOS/Linux 的 `~/.chrys` 或 Windows 的 `%APPDATA%/chrys`。扩展使用你的进程权限，只安装可信代码。
2. 确保没有同名的 `brief.py`、目录或已安装的 `chrys.extensions` 入口。多个同名来源会冲突。保留旧版备份时放在扩展搜索目录外。
3. 把 ZIP 解压到配置目录下的 `extensions/`。确认只有一层 `extensions/brief/__init__.py`。重启 iCode，在目标 Agent 的 Tools → Extensions 勾选 `brief` 并保存。也可以在 Agent YAML 顶层的 `extensions` 列表中追加 `brief`，保留已有条目。
4. 在新会话中确认工具列表包含 `inspect_brief`、`update_brief_requirements`、`update_brief` 和 `review_brief`。主会话沿用 0077 的需求提取和工具结果确认方式。Brief 通过下一次模型请求的上下文投递，独立版固定采用 injection，不改写工具返回值。

## 模型与时机

- 需求提取、Claim 维护、短检查、逐项评估和记录搜索都可使用 0076 的模型调用方式。插件读取 iCode 用户配置中选定的模型，通过 iCode 的客户端单独发送维护请求。默认输出上限为 16,384 token，要求 JSON，沿用 0076 对 OpenRouter 和 DeepSeek 关闭推理的设置。
- 默认按用户设置 `model.profile.active` 查找模型。能解析时，只有模型提供方与模型 ID 均匹配当前回调才发出维护请求。命令行或会话临时切换导致不匹配时，自动选择的配置会拒绝发送。iCode 回调不提供端点或配置 ID，若多个配置共用模型 ID，请显式指定。没有可解析的活动配置时保留 0077 的回调兼容路径，此时仍受宿主回调限制。
- 如需指定，请在配置目录的 `extension-data/brief/maintenance-profile.txt` 中只写已有 `models/<id>.yaml` 的文件名（去掉扩展名，仅字母、数字、下划线或连字符）。此选择覆盖自动选择，适用于全部长短请求。不要填密钥。重启生效，移走该文件后重启恢复默认。维护可能将需求、代码和工具输出发送给配置所指的服务，直接调用单独计费，不计入宿主回调统计。
- 模型观察回调只排队和投递。普通工具回调处理前一次已经确认的结果，可能多等一次工具调用。维护超时后保留目标证据序号，后续长回调可以续做。最后一次工具输出仍要等宿主确认，请在最后一项验证后调用 `review_brief`。直接回复且没有后续回调时，最后一批证据留待下回合处理。
- 出现 `next_action` 时先单独调用 `inspect_brief`，比较记录的范围和缺失条件。如果直接请求更新或复核，同一缺口会提示一次 `needs_inspect`。工具返回通过完整性检查后，下次模型请求才能确认这次查证。
- 0079：上一版 Brief 显示已满足、这一版不再满足的需求，会在 Brief 开头列出，并按原因合并，例如“R1–R17 之前由 E-028 支持，E-034 改动了某个测试文件后需要重新验证”，同时给出可一次恢复它们的测试文件。原因相同或依赖同一条 Claim 的需求共用一次 `inspect_brief`，不再逐条提示。整套测试命令后面接了 `git add` 等命令时，仍按套件运行处理，测试名可从同一文件此前的单独运行中取回。
- 插件目录：`icode.plugin.yaml` 和 `tools/`、`hooks/`、`contexts/`、`runtime/`、`model/`、`ui/` 六个扩展点配置在顶层；`hooks/` 里同时有工具钩子（after_tool、on_tool_result）和模型钩子（before_model、after_model），`runtime/` 对应 iCode 的 `@extension.runtime`。代码在 `scripts/brief/` 下，其中 `adapters/` 对接 iCode，`implementation/` 是不依赖 iCode 的核心。
- 0081：名称统一为 brief，逻辑不变。扩展目录由 `extensions/compass/` 改为 `extensions/brief/`，Agent 的 `extensions` 列表里写 `brief`；四个工具改名为 `inspect_brief`、`update_brief_requirements`、`update_brief`、`review_brief`；配置文件由 `compass.json` 改为 `brief.json`，数据目录由 `extension-data/compass/` 改为 `extension-data/brief/`。从旧版升级时删除旧的 `extensions/compass/`，并按新名字改 Agent 配置、配置文件名和 `maintenance-profile.txt` 的位置。旧会话在 `extension-data/compass/` 下的记录不会被读取，Brief 从空开始。
- 0084 只使用当前有效的验证建议。查阅时区分独立启动与重复执行。若自建测试的断言与需求冲突，先检查实现和无依赖场景，修复后复验。同一缺口反复出现时，说明具体阻塞原因，避免换名重测。
- 0083：仅操作 Git 索引且能完整识别写入范围时，保留与索引无关的测试证据。对独立性要求，模型会看到两次启动之间的断言，以区分首次按需启动和重复启动。若复核返回 needs_inspect，按提示单独查阅后应再次调用 review_brief。只有实际完成复核才会清除续查提醒。未解决的维护操作仍会阻止 review_ready。
- 0082：最终复核会核对因缺少更新观察而被拒的仓库状态停用请求。如果旧结论已经过期、无活动依赖，原替代提案又被后续结论替代，所有受影响的仓库要求都已用更新的同目录、同分支提交和干净工作区证据确认，复核会将旧请求标为已失效并保留原拒绝记录。其余未解决操作仍会阻止复核完成。
- `review_ready` 表示复核已生成。请同时看 `assessment` 和 `open_items`，有 `partial` 或 `unverified` 时仍要处理。提交后可用 `git status --short --branch && git log --oneline -1` 确认同仓库、同分支、干净工作区和提交号。行为需求仍需测试。
- 本分支在启用 Brief 的聊天会话中输入 `/brief-status` 或 `/brief status`，按一次回车打开当前会话的只读快照。查看状态不调用模型，不处理排队的证据。按 Enter 查看条目详情，Esc 返回，Brief & History 查看历史。
- `/brief check`、`/brief check R10` 和 `/brief update brief` 需要将扩展中的 `shortcuts/brief.md` 复制到配置目录的 `shortcuts/brief.md`，请先备份已有文件。这些快捷指令经过模型，可能产生费用。在原版宿主上，`/brief status` 也需要展开快捷指令再发送，会使用主模型。

```sh
uv run python -I ~/.chrys/extensions/brief/status.py /absolute/path/to/session
```

停用时取消勾选并重启。会话下的 `extension-data/brief/` 和用户模型配置均可保留。

## English

In 0084, current assessments guide inspection, updates and review. Distinguish a missing independent check from a contradictory test expectation. Reuse matching evidence, trace the implementation and verify a fix against the same failing case. Report unresolved gaps instead of repeating equivalent checks.

In 0083, verified Git index maintenance preserves unrelated test evidence. Isolation assessments compare ordered assertions and distinguish first use of a dependency from reactivation. After a review requests an inspection, look up the requested records alone and call review_brief again. The reminder clears when a review runs. Independent unresolved maintenance still blocks review_ready.

In 0082, final review can retire an obsolete repository-state deactivation rejected for lack of a newer observation. The old claim must have expired without active dependents. A later successor must independently support every affected repository requirement with current evidence of a clean checkout and commit in the same directory and on the same branch. The original rejection remains in the audit history. Other unresolved operations still block review.

Tested against iCode 0.39.0 at `f2edd1df`. Extract the ZIP into `~/.chrys/extensions/` (Windows `%APPDATA%/chrys/extensions/`) so that `brief/__init__.py` sits directly below that directory. Install trusted code only. Avoid duplicate Python entry points or files named brief. Restart iCode and enable brief under the agent's Tools → Extensions. Recheck compatibility after host upgrades because some internal Python types are still used.

All maintenance requests, including short checks, use the 0076 client path when the saved active profile matches the callback provider and model ID. Session overrides that mismatch the saved selection block this path. Without a resolvable saved profile, the limited callback path remains available. To select a specific endpoint, set `extension-data/brief/maintenance-profile.txt` in the user configuration directory to an existing model YAML ID and restart. This explicitly overrides automatic selection for all maintenance calls. These calls may send task and tool evidence to that provider, incur separate charges and are outside callback usage reporting.

Since 0081 every name is brief: install to `extensions/brief/`, list `brief` in the agent's `extensions`, and use `brief.json` and `extension-data/brief/`. The tools are `inspect_brief`, `update_brief_requirements`, `update_brief` and `review_brief`. Records an older version wrote under `extension-data/compass/` are not read.

Briefs arrive in model context. Ordinary tool callbacks process previously confirmed results. Interrupted work retains a retry cursor. A text-only finish can leave the last batch for the next turn. Since 0079 a Brief lists, grouped by cause, the requirements that the previous Brief showed as met and that lost their support, with the test files whose rerun can restore them; requirements that share a cause or a Claim share one inspection. A suite run followed by `git add` in the same command still counts as a suite run. Follow a suggested inspection before choosing another tool. Skipping it can return `needs_inspect` once for that gap. Call `review_brief` after the last check. A `review_ready` report may still list open requirements. Git status and HEAD can support a commit on the same branch. Behaviour still needs a passing test. The read-only command above accepts the session directory containing `extension-data/`. In this branch, use /brief-status or /brief status in the TUI to view the current session without a model call. Copy shortcuts/brief.md to the configuration shortcuts directory for /brief check and /brief update brief. These shortcuts use a model. On stock iCode, /brief status also uses a chat turn and may incur charges.
