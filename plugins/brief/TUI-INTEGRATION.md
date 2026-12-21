# 在 iCode 终端里打开 Brief 状态弹窗

适用于 Brief 0087（`536135a7`）和 iCode 0.39.0（宿主基线 `f2edd1df`）。本文随 Brief 插件分发。

**只想查看需求和历史记录，按第一节操作即可。** 如果希望 Agent 工作时也能随时查看，且查看时不发送聊天消息，按第二节接入本地命令。

| 使用方式 | 在 iCode 输入框中操作 | 是否需要改 iCode | 查看时是否调用模型 |
| --- | --- | --- | --- |
| 插件自带的快捷指令 | 输入 `/brief status`，展开后再按一次 Enter 发送 | 无需修改 | 经过主模型，可能计费 |
| 可选的本地命令 | 输入 `/brief-status` 或 `/brief status`，按一次 Enter | 需要可运行的 iCode 源码 | 本地读取，不发模型请求 |

## 1. 在原版 iCode 上使用弹窗

### 安装并启用

1. 退出 iCode。按 [Brief 安装说明](README.md#安装与使用) 安装插件。已安装的用户直接检查下方目录即可。配置目录通常为 macOS / Linux 的 `~/.chrys` 或 Windows 的 `%APPDATA%\chrys`。使用自定义配置目录时，请把下文的路径换成实际目录。
2. 把插件内的 [shortcuts/brief.md](shortcuts/brief.md) **复制**到配置目录的 `shortcuts/`。插件目录里的原件要保留。若目标已经有自定义文件，先备份到快捷指令目录之外。手改模板正文可能使插件无法识别展开后的请求。
3. 重启 iCode，在当前 Agent 的 **Tools → Extensions** 勾选 `brief` 并保存。也可以在该 Agent 的 YAML 顶层 `extensions` 列表追加 `brief`，保留已有条目。新会话的工具列表应能看到 `inspect_brief` 和 `review_brief`。

安装后需要能找到这些文件，注意目录层级。

```text
<配置目录>/
├── extensions/brief/
│   ├── __init__.py
│   ├── shortcuts/brief.md
│   └── scripts/brief/adapters/ui/status.py
└── shortcuts/brief.md
```

macOS / Linux 已安装插件时，可用下面的命令复制快捷指令。已有同名文件时，`cp -i` 会询问是否覆盖。

```sh
cfg="$HOME/.chrys"
mkdir -p "$cfg/shortcuts"
cp -i "$cfg/extensions/brief/shortcuts/brief.md" "$cfg/shortcuts/brief.md"
```

### 打开并验证

在终端启动 `icode`，打开一个已使用 Brief 的会话。等 Agent 空闲，在 **iCode 聊天输入框** 输入 `/brief status`。第一次按 Enter 会展开快捷指令。看到末尾参数是 `status` 后，再按 Enter 发送。只看到一段提示词时，通常还没发送。

弹窗中可查看需求、约束、Claim 和证据。选中一项按 Enter 打开详情，按 Esc 返回。点击 **Brief & History** 可查看该会话保存的历史记录。弹窗显示打开时的快照，要看最新状态，请关闭再打开。

查看本身不会触发 Brief 维护、处理排队证据或重新评审。0087 默认在 `review_brief()` 时评估需求，首次评审前可能显示 `unassessed`。需要更新结论时，让 Agent 在补验后调用 `review_brief()`。

## 2. 可选：把查看操作接成 iCode 本地命令

如果只装了发布版可执行文件，可以继续使用第一节。以下步骤供能从源码运行 iCode 的用户使用。**补丁会修改你本地的 iCode 源码**，不需要替换 Brief 0087。只想用本地查看命令时，仍需安装并启用插件，但可以不复制快捷指令。使用 `/brief check` 和 `/brief update` 时仍需快捷指令。

### 应用补丁

本文末尾附有完整 Git 补丁。下载时请保存原始 Markdown 文件，勿从网页渲染结果中复制。补丁取自 0084 的 TUI 实现，只包含宿主命令、翻译、帮助和测试，保留 0087 的插件代码。无需拉取旧分支。

在 iCode 源码根目录执行。建议使用干净的工作副本。若本文已在仓库里，把第一行换成 `guide="$PWD/plugins/brief/TUI-INTEGRATION.md"`。如果单独下载了本文，填入它的完整路径。

```sh
guide="$HOME/.chrys/extensions/brief/TUI-INTEGRATION.md"
git apply --stat "$guide"
git apply --check "$guide" && git apply "$guide"
```

先确认统计只列出下文所述的 10 个文件。若检查失败，停止应用，核对宿主版本和已有改动。遇到不同版本时，可参考第三节手工接入，避免强制覆盖。检查成功后，在同一源码根目录启动刚修改的版本。

```sh
uv sync
uv run icode
```

### 验收和撤回

- 在已有 Brief 记录的会话中输入 `/brief-status`，按一次 Enter 应打开弹窗。关闭后聊天中不应多出消息。再测 `/brief status`，即使安装了同名快捷指令，也应直接打开弹窗。
- 在 Agent 运行时打开弹窗，确认看到当前会话的状态。再恢复一个保存过 Brief 的历史会话，确认历史内容随会话切换。
- `/brief check R10` 和 `/brief update brief` 仍走原来的快捷指令。测试分发时只检查展开结果即可，发送更新请求会触发维护。
- 若要撤回，在保留原始 Markdown 和 `guide` 变量的同一终端执行以下命令，然后重启。若检查失败，请先核对后续改动。

```sh
git apply -R --check "$guide" && git apply -R "$guide"
```

## 3. 弹窗如何工作，换版本时改哪里

**插件负责画界面。** [入口文件](__init__.py) 的 `capture()` 接收主会话用户输入。[status_requested()](scripts/brief/adapters/context.py) 识别完整的状态请求。对用户主动发出的请求，`_show_status()` 检查当前 Textual 应用、会话 ID 和存储目录，避免重复打开或串到其他会话。随后它调用 [status_snapshot()](scripts/brief/adapters/ui/commands.py) 取快照，通过 `app.push_screen(BriefStatusDialog(...))` 显示 [状态页](scripts/brief/adapters/ui/status.py)。历史通过 `brief_history()` 按需读取。要改详情布局，看 [details.py](scripts/brief/adapters/ui/details.py)。

**本地命令让 iCode 在发送消息前打开同一个弹窗。** 仅在插件的 `ui/brief.yaml` 中声明命令，无法在这个版本的宿主里注册系统命令。手动移植时，重点检查 `src/chrys/app/tui/screens/main/` 下的三个文件。

| 文件 | 需要接入的逻辑 |
| --- | --- |
| `commands.py` | 注册 `brief-status`，允许在运行中查看。将命令的动作通过 `brief_status` 转发给 `open_brief_status`。 |
| `suggestions.py` | 在 `resolve_typed_name` 和 `dispatch_slash_command` 两处，解析快捷指令之前，把恰好由 `/brief`、`status` 两个词组成的输入转到 `/brief-status`。保留其他子命令原有行为。 |
| `screen.py` | 绑定 `action_brief_status`。核对 Agent 已启用 Brief、插件已加载、当前会话匹配。用 [command_session()](scripts/brief/adapters/session/tool_session.py) 取活动实例。若历史会话没有活动实例，只从该会话的 `extension-data/brief/session.json` 恢复，使用 `model=None`。最后调用插件的 `_show_status(runtime)`。 |

补丁还同步了两份命令手册、两个翻译文件和三个测试文件。本地命令依赖宿主内部的 `_chrys_extension_brief` 模块名和插件会话接口。更新 iCode 后若接口变化，请先核对上述三处，并重新验证命令分发、会话隔离和历史读取。

## 4. 常见问题

| 现象 | 检查方法 |
| --- | --- |
| 输入 `/brief` 只看到 Prompt Shortcuts | 原版 iCode 的正常表现。完整输入 `/brief status` 并发送。要在 System Commands 中看到 `/brief-status`，需要第二节补丁。 |
| 输入后只显示用法，或提示 Brief 未接入 | 确认当前 Agent 的工具列表和配置目录。将全局快捷指令与当前插件自带的 `shortcuts/brief.md` 对照，更新旧模板并重启。 |
| 只有文本，没有弹窗 | 确认正在使用交互式 Textual TUI。无界面运行无法显示弹窗。查看日志中是否有 `Brief dialog unavailable`。 |
| 应用补丁后仍然展开提示词 | 从已修改的源码根目录执行 `uv run icode`，确认没有启动系统里另一份 `icode`。先试 `/brief-status`。 |
| 提示当前会话没有 Brief | 确认该会话已经启用插件并产生记录。不要把其他会话的 `session.json` 复制过来。 |

<details>
<summary>展开查看 iCode 0.39.0 本地命令补丁（可选）</summary>

```diff
diff --git a/docs/en/reference/tui-slash-commands.md b/docs/en/reference/tui-slash-commands.md
index 0c159559..a82e3003 100644
--- a/docs/en/reference/tui-slash-commands.md
+++ b/docs/en/reference/tui-slash-commands.md
@@ -28,7 +28,7 @@ ## Command reference

 The table below lists all built-in slash commands in iCode.

-While the agent is running, most commands appear dimmed in the `/` list and show a warning if you press **Enter**. Only `/btw`, `/copy`, `/diff`, `/approval`, `/models`, `/agents`, `/runtime`, `/usage`, `/help`, and `/man` remain available.
+While the agent is running, most commands appear dimmed in the `/` list and show a warning if you press **Enter**. Only `/btw`, `/copy`, `/diff`, `/approval`, `/models`, `/agents`, `/brief-status`, `/runtime`, `/usage`, `/help`, and `/man` remain available.

 Notation:

@@ -65,6 +65,7 @@ ## Command reference
 | `/buddy [command]` | — | Manage your Buddy companion. Only `hatch` is available before hatching. | No argument: press **Space** or **Enter** to list commands.<br>`hatch`: hatch a new companion.<br>`info`: show companion info.<br>`pet`: interact and generate a reply.<br>`mute`: toggle notifications.<br>`name <new-name>`: rename to `new-name`. |
 | `/agents [target]` | `/agent`<br>`/config` | Open the agent configuration dialog. See [Open the agent configuration window](../guides/configuration/agents.md#open-the-agent-configuration-window). | No argument: press **Space** or **Enter** to list tabs.<br>`target`: open a specific tab (`basic`, `instructions`, `tools`, `sub-agents`, `skills`, `mcp`, `memory`, `compaction`).<br>Aliases: `subagents` -> `sub-agents`, `skill` -> `skills`. |
 | `/reload` | — | When idle with the theme editor closed, reload settings, agent and model profiles, [hooks](../guides/extensions/hooks.md#apply-edits-with-reload), memory files, skills, [themes](themes.md), and [shortcuts](../guides/extensions/shortcuts.md), and [reconnect MCP servers](../guides/extensions/mcp.md#reconnect-with-reload). | — |
+| `/brief-status` | `/brief status` | Open the read-only Brief dialog for this session. Press **Esc** to return to chat. No message is sent. | — |
 | `/runtime` | `/details` | Open the "Runtime Details" dialog to inspect the current model profile and model ID, built-in tools by kind, context tools, sub-agent tools, MCP tools by server, prompt shortcuts and skills by source, loaded hooks, and preconfigured memory files. | — |
 | `/usage` | — | Open the token usage window showing totals, trends, and speed across sessions. See [Check token usage and speed](../guides/daily-use/sessions.md#check-token-usage-and-speed). | — |
 | `/settings [tab]` | — | Open the settings dialog. See [Configure iCode settings](../guides/configuration/settings.md#settings-dialog). | `tab`: open a specific tab (`general`, `models`, `safety`, `sessions`, `tools`, `notifications`). Omit and press **Space** or **Enter** to list tabs. |
diff --git a/docs/zh-Hans/reference/tui-slash-commands.md b/docs/zh-Hans/reference/tui-slash-commands.md
index f4583a83..0246236e 100644
--- a/docs/zh-Hans/reference/tui-slash-commands.md
+++ b/docs/zh-Hans/reference/tui-slash-commands.md
@@ -28,7 +28,7 @@ ## 命令参考

 下表列出 iCode 的内置斜杠命令。

-智能体运行期间，多数命令在 `/` 列表中呈灰色不可用，按 **Enter** 只会提示无法执行。运行期间仍可用的命令为 `/btw`、`/copy`、`/diff`、`/approval`、`/models`、`/agents`、`/runtime`、`/usage`、`/help` 和 `/man`。
+智能体运行期间，多数命令在 `/` 列表中呈灰色不可用，按 **Enter** 只会提示无法执行。运行期间仍可用的命令为 `/btw`、`/copy`、`/diff`、`/approval`、`/models`、`/agents`、`/brief-status`、`/runtime`、`/usage`、`/help` 和 `/man`。

 表中符号约定：

@@ -65,6 +65,7 @@ ## 命令参考
 | `/buddy [command]` | — | 管理 Buddy 伙伴。孵化前仅可用 `hatch`，孵化后可使用其余子命令。 | 省略参数：按空格键或 **Enter** 显示可用命令。<br>`hatch`：孵化新伙伴。<br>`info`：查看伙伴信息。<br>`pet`：与伙伴互动并生成回复。<br>`mute`：开启或关闭伙伴通知。<br>`name <new-name>`：将伙伴重命名为 `new-name`。 |
 | `/agents [target]` | `/agent`<br>`/config` | 打开智能体配置窗口。详见[配置智能体](../guides/configuration/agents.md#打开智能体配置窗口)。 | 省略参数：按空格键或 **Enter** 显示可用标签页。<br>`target`：直接打开指定标签页，可选 `basic`、`instructions`、`tools`、`sub-agents`、`skills`、`mcp`、`memory`、`compaction`。<br>参数别名：`subagents` 等同于 `sub-agents`，`skill` 等同于 `skills`。 |
 | `/reload` | — | 空闲且主题编辑器关闭时，重新读取设置、智能体与模型配置、[钩子](../guides/extensions/hooks.md#用-reload-应用修改)、记忆文件、Skills、[主题](themes.md)及[快捷指令](../guides/extensions/shortcuts.md)，并[重新连接 MCP 服务器](../guides/extensions/mcp.md#用-reload-重新连接)。 | — |
+| `/brief-status` | `/brief status` | 打开当前会话的只读 Brief 状态与历史弹窗。按 **Esc** 返回聊天，不发送消息。 | — |
 | `/runtime` | `/details` | 打开“运行时详情”窗口，查看当前模型配置与模型 ID、按类别分组的内置工具、上下文管理工具、子智能体工具、按服务器分组的 MCP 工具、按来源分组的快捷指令与 Skills、已加载的钩子及预配置记忆文件。 | — |
 | `/usage` | — | 打开 token 用量窗口，查看所有会话的合计、趋势与速度。详见[查看 token 用量和速度](../guides/daily-use/sessions.md#查看-token-用量和速度)。 | — |
 | `/settings [tab]` | — | 打开设置窗口。详见[配置 iCode 设置](../guides/configuration/settings.md#设置窗口)。 | `tab`：直接打开指定标签页，可选 `general`、`models`、`safety`、`sessions`、`tools`、`notifications`；省略时按空格键或 **Enter** 显示列表。 |
diff --git a/locales/chrys.pot b/locales/chrys.pot
index dc40e982..6fd3c2d7 100644
--- a/locales/chrys.pot
+++ b/locales/chrys.pot
@@ -5543,6 +5543,25 @@ msgstr ""
 msgid "tui.binding.trajectory"
 msgstr ""

+#. English: Could not read the Brief for this session.
+#. chrys-meta={"fingerprint":"09715eb5fedab8a6fe991342537de0b633a449dd49cae5a321e3c19f0233ab5f","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/screen.py
+msgid "tui.brief.error"
+msgstr ""
+
+#. English: No Brief is available for this session. Enable Brief and send a
+#. task first.
+#. chrys-meta={"fingerprint":"503a3e426a376c6a962044ad60683809b966c440f244788d3162f3c813a9ad33","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/screen.py
+msgid "tui.brief.unavailable"
+msgstr ""
+
+#. English: Use /brief-status or /brief status.
+#. chrys-meta={"fingerprint":"1fab00624bf71e6c89409dc01f2f34fd4a9de898148dedc5edcaada6bb561965","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/screen.py
+msgid "tui.brief.usage"
+msgstr ""
+
 #. English: Answer
 #. chrys-meta={"fingerprint":"4a0af57df1047a39b77bfcd4c6c440fd72a7bd4fe7633d6b27867ce1a315e7dc","multiline":false,"placeholders":[]}
 #: src/chrys/app/tui/widgets/btw.py
@@ -6283,6 +6302,12 @@ msgstr ""
 msgid "tui.commands.description.approval"
 msgstr ""

+#. English: View Brief status and history (/brief status)
+#. chrys-meta={"fingerprint":"ce5d9a9a32732e80866048efee39237502f739db569d4c08a44d7459eddd0773","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/commands.py
+msgid "tui.commands.description.brief_status"
+msgstr ""
+
 #. English: Ask a side question without changing the main task
 #. chrys-meta={"fingerprint":"a4bd6b9c446277437e73faadd25d474ce39e9efc76e2d7fe80c58d5decb4141e","multiline":false,"placeholders":[]}
 #: src/chrys/app/tui/screens/main/commands.py
diff --git a/locales/zh-Hans/LC_MESSAGES/chrys.po b/locales/zh-Hans/LC_MESSAGES/chrys.po
index f6148b0c..62a57f56 100644
--- a/locales/zh-Hans/LC_MESSAGES/chrys.po
+++ b/locales/zh-Hans/LC_MESSAGES/chrys.po
@@ -5579,6 +5579,25 @@ msgstr "切换视图"
 msgid "tui.binding.trajectory"
 msgstr "轨迹"

+#. English: Could not read the Brief for this session.
+#. chrys-meta={"fingerprint":"09715eb5fedab8a6fe991342537de0b633a449dd49cae5a321e3c19f0233ab5f","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/screen.py
+msgid "tui.brief.error"
+msgstr "无法读取当前会话的 Brief。"
+
+#. English: No Brief is available for this session. Enable Brief and send a
+#. task first.
+#. chrys-meta={"fingerprint":"503a3e426a376c6a962044ad60683809b966c440f244788d3162f3c813a9ad33","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/screen.py
+msgid "tui.brief.unavailable"
+msgstr "当前会话没有可查看的 Brief，请启用 Brief 并先发送一个任务。"
+
+#. English: Use /brief-status or /brief status.
+#. chrys-meta={"fingerprint":"1fab00624bf71e6c89409dc01f2f34fd4a9de898148dedc5edcaada6bb561965","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/screen.py
+msgid "tui.brief.usage"
+msgstr "请使用 /brief-status 或 /brief status。"
+
 #. English: Answer
 #. chrys-meta={"fingerprint":"4a0af57df1047a39b77bfcd4c6c440fd72a7bd4fe7633d6b27867ce1a315e7dc","multiline":false,"placeholders":[]}
 #: src/chrys/app/tui/widgets/btw.py
@@ -6334,6 +6353,12 @@ msgstr "管理智能体配置"
 msgid "tui.commands.description.approval"
 msgstr "切换审批模式：manual → auto → bypass"

+#. English: View Brief status and history (/brief status)
+#. chrys-meta={"fingerprint":"ce5d9a9a32732e80866048efee39237502f739db569d4c08a44d7459eddd0773","multiline":false,"placeholders":[]}
+#: src/chrys/app/tui/screens/main/commands.py
+msgid "tui.commands.description.brief_status"
+msgstr "查看 Brief 状态和历史（/brief status）"
+
 #. English: Ask a side question without changing the main task
 #. chrys-meta={"fingerprint":"a4bd6b9c446277437e73faadd25d474ce39e9efc76e2d7fe80c58d5decb4141e","multiline":false,"placeholders":[]}
 #: src/chrys/app/tui/screens/main/commands.py
diff --git a/src/chrys/app/tui/screens/main/commands.py b/src/chrys/app/tui/screens/main/commands.py
index edaa117b..27ddcf61 100644
--- a/src/chrys/app/tui/screens/main/commands.py
+++ b/src/chrys/app/tui/screens/main/commands.py
@@ -145,6 +145,9 @@ def workspace_folder_argument_matches(arguments: str, selected: str) -> bool:
     "tui.commands.description.runtime",
     fallback="Show active model, tools, skills, and files",
 )
+_DESCRIPTION_BRIEF_STATUS = msg(
+    "tui.commands.description.brief_status", fallback="View Brief status and history (/brief status)"
+)
 _DESCRIPTION_USAGE = msg(
     "tui.commands.description.usage",
     fallback="Show token usage and speed across all sessions",
@@ -569,6 +572,7 @@ def open_agent_config_tab(self, tab: str) -> None: ...
     def reload_settings(self) -> None: ...
     def runtime_details(self) -> None: ...
     def usage(self) -> None: ...
+    def brief_status(self, arg: str) -> None: ...
     def open_settings(self, tab: str) -> None: ...
     def show_man_pages(self, pages: list[ManPageSpec], *, start_index: int = 0) -> None: ...
     def notify_warning(
@@ -622,6 +626,7 @@ class SlashCommandActions:
     show_manual_pages: Callable[[list[ManPageSpec], int], None]
     warn: Callable[[MessageRef | str, MessageRef | str, float | None], None]
     run_workspace_command: Callable[[str], None] = lambda _arg: None
+    open_brief_status: Callable[[str], None] = lambda _arg: None
     is_workspace_assigned: Callable[[], bool] = lambda: False
     list_workspace_choices: Callable[[str], list[tuple[str, str]]] = lambda _action: []
     refresh_workspace_choices: Callable[[str], None] = lambda _action: None
@@ -736,6 +741,9 @@ def runtime_details(self) -> None:
     def usage(self) -> None:
         self.show_usage()

+    def brief_status(self, arg: str) -> None:
+        self.open_brief_status(arg)
+
     def open_settings(self, tab: str) -> None:
         self.configure_settings(tab)

@@ -1220,6 +1228,13 @@ def _man_subcommands() -> list[tuple[str, str]]:
                 allow_while_running=True,
                 man_page=_MAN_RUNTIME_BODY.bind(),
             ),
+            SlashCommandDef(
+                "brief-status",
+                _DESCRIPTION_BRIEF_STATUS.bind(),
+                action=actions.brief_status,
+                allow_while_running=True,
+                synopsis="/brief-status",
+            ),
             SlashCommandDef(
                 "usage",
                 _DESCRIPTION_USAGE.bind(),
diff --git a/src/chrys/app/tui/screens/main/screen.py b/src/chrys/app/tui/screens/main/screen.py
index 45860daf..fe13ac09 100644
--- a/src/chrys/app/tui/screens/main/screen.py
+++ b/src/chrys/app/tui/screens/main/screen.py
@@ -220,6 +220,11 @@
 type StartupRestore = Literal["restored", "declined", "failed"] | Error
 """Startup restore result; ``declined`` means the user chose no folder for a session whose folder is gone."""

+_BRIEF_UNAVAILABLE = msg(
+    "tui.brief.unavailable", fallback="No Brief is available for this session. Enable Brief and send a task first."
+)
+_BRIEF_USAGE = msg("tui.brief.usage", fallback="Use /brief-status or /brief status.")
+_BRIEF_ERROR = msg("tui.brief.error", fallback="Could not read the Brief for this session.")
 _BYPASS_STARTUP_WARNING = msg(
     "tui.startup.approval.bypass",
     fallback="Approval mode is bypass. Tool calls will run without asking for approval.",
@@ -1031,8 +1036,54 @@ def _new_slash_command_actions(self) -> SlashCommandActions:
                 start_index=start_index,
             ),
             warn=self._warn_slash_command,
+            open_brief_status=self.action_brief_status,
         )

+    def action_brief_status(self, arg: str) -> None:
+        """Open the loaded extension's read-only dialog for this session only."""
+        import sys
+        from importlib import import_module
+
+        if arg.strip():
+            self._warn_slash_command(_BRIEF_USAGE.bind())
+            return
+        provider = self._services.engine_provider
+        engine = provider() if provider is not None else None
+        plugin = sys.modules.get("_chrys_extension_brief")
+        if (
+            engine is None
+            or plugin is None
+            or not engine.session_dir
+            or not engine.agent_profile
+            or "brief" not in engine.agent_profile.extensions
+            or (self.chat_session_id and self.chat_session_id != engine.session_id)
+        ):
+            self._warn_slash_command(_BRIEF_UNAVAILABLE.bind())
+            return
+        directory = engine.session_dir / "extension-data" / "brief"
+        try:
+            sessions = import_module(f"{plugin.__name__}.scripts.brief.adapters.session.tool_session")
+            runtime = sessions.command_session(directory, engine.session_id)
+            if runtime is None:
+                # A restored chat may have no attached turn. Read only its checkpoint.
+                if not (directory / "session.json").is_file():
+                    self._warn_slash_command(_BRIEF_UNAVAILABLE.bind())
+                    return
+                runtime = sessions.ToolBrief(directory, directory, session_id=engine.session_id)
+                runtime.artifacts = sessions.Artifacts()
+                runtime.gate = sessions.BriefGate(
+                    model=None,
+                    artifacts=runtime.artifacts,
+                    directory=directory,
+                    cwd=directory,
+                    session_id=engine.session_id,
+                    phase="icode",
+                )
+                runtime.gate.bind()
+            plugin._show_status(runtime)
+        except ImportError, AttributeError, OSError, ValueError, RuntimeError, KeyError, TypeError:
+            self._warn_slash_command(_BRIEF_ERROR.bind())
+
     def action_btw(self, question: str) -> None:
         """Ask a side question, or reopen this session's completed questions."""
         if self._workflow.workflow_mode or self._state.transition_busy:
diff --git a/src/chrys/app/tui/screens/main/suggestions.py b/src/chrys/app/tui/screens/main/suggestions.py
index a09fcbe0..5ff992b7 100644
--- a/src/chrys/app/tui/screens/main/suggestions.py
+++ b/src/chrys/app/tui/screens/main/suggestions.py
@@ -168,6 +168,11 @@ def _prompt_row_value(shortcut: PromptShortcut) -> str:
     return f"/{shortcut.name}"


+def _local_command_text(text: str) -> str:
+    """Resolve only the status request locally, before the /brief shortcut expands."""
+    return "/brief-status" if text.split() == ["/brief", "status"] else text
+
+
 class SuggestionHandler:
     """Manages the suggestion list popup lifecycle for /, @, #, and $ triggers.

@@ -267,7 +272,7 @@ def abort_gc_freeze(self) -> None:

     def dispatch_slash_command(self, text: str, *, draft: ChatDraft | None = None) -> bool:
         """Try to match and execute a slash command. Returns True if handled."""
-        slash = parse_slash_draft(text)
+        slash = parse_slash_draft(_local_command_text(text))
         if slash is None or not slash.name:
             return False
         name = slash.name
@@ -808,7 +813,7 @@ def resolve_typed_name(self, text: str) -> TypedName:
         name that is no command or skill is ``pending``: acted on now, a
         shortcut would go to the model as plain text, unexpanded.
         """
-        slash = parse_slash_draft(text.strip())
+        slash = parse_slash_draft(_local_command_text(text.strip()))
         if slash is None or not slash.name:
             return TypedName("none")
         name, arguments = slash.name, slash.arguments
diff --git a/tests/app/tui/i18n/test_command_suggestions_i18n.py b/tests/app/tui/i18n/test_command_suggestions_i18n.py
index fff0cdf4..c4c63afe 100644
--- a/tests/app/tui/i18n/test_command_suggestions_i18n.py
+++ b/tests/app/tui/i18n/test_command_suggestions_i18n.py
@@ -216,6 +216,7 @@ def capture_pages(pages: list[ManPageSpec], *, start_index: int = 0) -> None:
         "  /agents       - Manage agent configs\n"
         "  /reload       - Reload settings, profiles, memory, skills, hooks, MCP servers, themes and prompt shortcuts\n"
         "  /runtime      - Show active model, tools, skills, and files\n"
+        "  /brief-status - View Brief status and history (/brief status)\n"
         "  /usage        - Show token usage and speed across all sessions\n"
         "  /settings     - Open the Settings panel\n"
         "  /workflow     - Open Workflow mode and select a workflow\n"
@@ -258,6 +259,7 @@ def capture_pages(pages: list[ManPageSpec], *, start_index: int = 0) -> None:
     localized_new = ManPageDialog(pages, start_index=start_index)._render_page(new_page)
     assert "可用命令" in localized_index
     assert "  /new          - 开始新会话" in localized_index
+    assert "  /brief-status - 查看 Brief 状态和历史" in localized_index
     assert "开始一个全新的 iCode 会话。" in localized_new


diff --git a/tests/app/tui/screens/test_prompt_shortcuts.py b/tests/app/tui/screens/test_prompt_shortcuts.py
index 6e0d01a7..530986a1 100644
--- a/tests/app/tui/screens/test_prompt_shortcuts.py
+++ b/tests/app/tui/screens/test_prompt_shortcuts.py
@@ -881,3 +881,27 @@ async def test_a_quote_label_among_shortcut_arguments_stays_one_argument(
         )
         assert chat.chat_draft().sent_text() == "Use a formal tone for:\n> the meeting moved to noon"
         assert sent.texts == []
+
+
+@pytest.mark.parametrize("command", ["/brief-status", "/brief status"])
+async def test_brief_status_dispatches_before_the_brief_shortcut(
+    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
+) -> None:
+    """One Enter reaches the local action even when the Brief shortcut is installed."""
+    _global_shortcut("brief", "Inspect $1")
+    opened: list[str] = []
+
+    def record_status(_screen: MainScreen, arg: str) -> None:
+        opened.append(arg)
+
+    monkeypatch.setattr(MainScreen, "action_brief_status", record_status)
+    app = make_chrys_app(tmp_path / "state")
+    async with app.run_test(size=(120, 40)) as pilot:
+        main, chat, sent = await _ready(pilot, monkeypatch)
+        for other in ("/brief check R10", "/brief update brief", "/brief status extra"):
+            assert main._suggestions.resolve_typed_name(other).kind == "shortcut"
+        await _type(pilot, command)
+        await pilot.press("enter")
+        assert opened == [""]
+        assert chat.text == ""
+        assert sent.texts == []
diff --git a/tests/foundation/i18n/_catalog_oracle_ids.py b/tests/foundation/i18n/_catalog_oracle_ids.py
index efa850d8..4ff0b35e 100644
--- a/tests/foundation/i18n/_catalog_oracle_ids.py
+++ b/tests/foundation/i18n/_catalog_oracle_ids.py
@@ -482,6 +482,10 @@
     "tui.commands.description.rename",
     "tui.commands.description.resume",
     "tui.commands.description.rollback",
+    "tui.brief.unavailable",
+    "tui.brief.usage",
+    "tui.brief.error",
+    "tui.commands.description.brief_status",
     "tui.commands.description.runtime",
     "tui.commands.description.sessions",
     "tui.commands.description.theme",
```

</details>
