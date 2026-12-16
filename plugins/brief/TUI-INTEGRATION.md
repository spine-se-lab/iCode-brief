# Brief 0084 在 iCode 中如何打开状态弹窗

## 结论

iCode 负责识别命令和选择当前会话，Brief 负责读取账本、生成快照和绘制弹窗。输入 `/brief-status` 或 `/brief status` 后按一次回车即可查看。查看时不会提交聊天消息、请求模型、运行维护或把待处理证据标为已处理。

插件仍可独立安装。原版 iCode 将 `/brief` 当作提示词快捷指令，展开并发送后会进入聊天流程。要实现一次回车直接打开弹窗，本分支在 iCode 的 Textual 界面增加了本地命令。

## 宿主改动范围

相对 iCode 开发分支的 `a6c0589c`，宿主运行时源码只涉及以下 3 个文件，共增加 73 行、删除 2 行。插件从 0082 更新到 0084 的改动、翻译、文档和测试另计。

| 位置 | 改动 | 为什么需要 |
| --- | --- | --- |
| [commands.py](../../src/chrys/app/tui/screens/main/commands.py) | +15。注册 `brief-status` 和界面回调，允许在 Agent 运行时查看 | 让命令出现在 System Commands 列表里 |
| [suggestions.py](../../src/chrys/app/tui/screens/main/suggestions.py) | +7 / −2。识别与分发时均把两个词的 `/brief status` 转到本地命令 | 先于快捷指令展开生效。`/brief check R10` 和 `/brief update brief` 继续走原路径 |
| [screen.py](../../src/chrys/app/tui/screens/main/screen.py) | +51。校验插件、Agent 和会话身份，选择当前运行实例或读取已保存的会话，调用插件的弹窗入口 | 运行中和历史会话均可查看。未加载插件、会话不匹配或缺少记录时显示提示 |

没有改动 iCode 引擎、模型请求、工具执行、会话序列化、无界面 CLI 或 ACP。翻译与用户手册随命令更新。可在仓库根目录执行 `git diff --numstat a6c0589c HEAD -- src/chrys` 复核范围。

## 一次查看的流程

1. 输入栏将两种写法交给同一条系统命令。带额外参数的 `/brief status extra` 不会匹配这个别名。
2. 主界面核对当前 Agent 已启用 Brief，且聊天界面和引擎指向同一个会话。插件通过会话目录和 ID 查找对应的活动实例。
3. 如果恢复历史会话时没有活动实例，就从该会话的 `extension-data/brief/session.json` 读入检查点，使用 `model=None`，不启动新任务。
4. [插件入口](./__init__.py) 的 `_show_status` 再次核对会话，调用 [status_snapshot](./scripts/brief/adapters/ui/commands.py) 读取快照，推入 [BriefStatusDialog](./scripts/brief/adapters/ui/status.py)。历史页按需读取该会话的 `ledger/claims/briefs/`。
5. 按 Enter 看详情，Esc 返回。弹窗打开后展示的是打开时的快照。需要最新内容时关闭再打开。单独通过 `/brief update brief` 触发维护可能产生模型费用。

## 兼容性与边界

- 宿主直接依赖插件加载名称 `_chrys_extension_brief`、内部类、检查点格式和 `_show_status`。这些接口随版本改变时需要一起复测。系统命令即使未启用插件也会出现在列表里。
- 这次修改没有新增通用的插件命令注册接口。若上游以后提供此能力，可将会话读取与命令注册都移回插件。
- 只读范围是 Brief 查看操作。iCode 本身仍可更新最近会话等界面记录。历史快照不验证当前机器的代码，也不保证每条需求都有独立的测试。

## 复核方法

按 [插件安装说明](README.md) 启用 Brief。用本分支的 `uv run icode` 打开已有 Brief 的会话。输入两种命令分别验证，确认一次回车打开、Esc 返回，聊天消息数不增加，查看前后 Brief 账本不变。自动化入口为 `uv run pytest -n0 tests/app/tui/screens/test_prompt_shortcuts.py -k brief_status`。

## 怎样核对右侧 Chat

选择 iCode 0.39.0 原生记录的会话，打开右侧 Chat。用户提交一次任务，Messages 应只列出这条用户输入。Brief 的自动提醒保存在 `state.context_delivery` 中，模型可以收到提醒，界面不会为它们增加用户消息。弹窗本身也不增加消息。

旧版 middleware 把提醒作为带 `_injected` 标记的用户消息写进历史。仅在新版 iCode 中重开旧会话，Chat 仍会列出这些旧消息。核对新版的投递方式时，需使用升级后实际运行的会话。

配套演示使用 0081 第三轮的原生会话，在本分支用 0084 查看。示例中 17 条功能需求和 2 条约束均标为 met，第 19 版，8 条活跃 Claim。最后一次复核因维护操作未完成返回 `review_incomplete`。需求状态与复核结果是两个独立指标。会话数据单独分发，不在仓库中。
