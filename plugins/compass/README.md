# Compass 0077 · iCode 目录扩展

适配 iCode 0.39.0 的 main 快照 `f2edd1df`。直接使用 Python 扩展加载器，无需修改宿主、安装额外的 Compass 包或注册 TUI 命令。部分实现仍引用 iCode 内部 Python 类型，升级 iCode 后请重新验证。

## 安装与使用

1. 退出 iCode。配置目录通常是 macOS/Linux 的 `~/.chrys` 或 Windows 的 `%APPDATA%/chrys`。扩展使用你的进程权限，只安装可信代码。
2. 确保没有同名的 `compass.py`、目录或已安装的 `chrys.extensions` 入口。多个同名来源会冲突。保留旧版备份时放在扩展搜索目录外。
3. 把 ZIP 解压到配置目录下的 `extensions/`。确认只有一层 `extensions/compass/__init__.py`。重启 iCode，在目标 Agent 的 Tools → Extensions 勾选 `compass` 并保存。也可以在 Agent YAML 顶层的 `extensions` 列表中追加 `compass`，保留已有条目。
4. 在新会话中确认工具列表包含 `inspect_compass_brief`、`update_compass_requirements`、`update_compass_brief` 和 `review_compass_brief`。主会话保留 0077 的需求、证据和维护策略。Brief 通过下一次模型请求的上下文投递，独立版固定采用 injection，不改写工具返回值。

## 模型与时机

- 需求提取、Claim 维护、短检查、逐项评估和记录搜索都可使用 0076 的模型调用方式。插件读取 iCode 用户配置中选定的模型，通过 iCode 的客户端单独发送维护请求。默认输出上限为 16,384 token，要求 JSON，沿用 0076 对 OpenRouter 和 DeepSeek 关闭推理的设置。原有 0077 观察窗口和收尾时机不变。
- 默认按用户设置 `model.profile.active` 查找模型。能解析时，只有模型提供方与模型 ID 均匹配当前回调才发出维护请求。命令行或会话临时切换导致不匹配时，自动选择的配置会拒绝发送。iCode 回调不提供端点或配置 ID，若多个配置共用模型 ID，请显式指定。没有可解析的活动配置时保留 0077 的回调兼容路径，此时仍受宿主回调限制。
- 如需指定，请在配置目录的 `extension-data/compass/maintenance-profile.txt` 中只写已有 `models/<id>.yaml` 的文件名（去掉扩展名，仅字母、数字、下划线或连字符）。此选择覆盖自动选择，适用于全部长短请求。不要填密钥。重启生效，移走该文件后重启恢复默认。维护可能将需求、代码和工具输出发送给配置所指的服务，直接调用单独计费，不计入宿主回调统计。
- 模型观察阶段每次最多尝试维护 1.5 秒，超时会记录待办，在后续普通工具回调或下一回合重试，较长的重试可能增加等待时间。无待执行工具的正常文本回复会触发收尾尝试。宿主没有正式的回合结束回调，中断、异常和没有后续回调的会话无法保证及时收尾。重要结项请先让 Agent 调用 `review_compass_brief`，检查剩余验证。
- 独立版没有旧版的 `/compass` 面板和命令。可对包含 `extension-data/` 的会话目录执行以下只读查询。输出包含 Brief、需求状态、待处理观察数和延期标记，请按会话内容保护。

```sh
uv run python -I ~/.chrys/extensions/compass/status.py /absolute/path/to/session
```

停用时取消勾选并重启。会话下的 `extension-data/compass/` 和用户模型配置均可保留。

## English

Tested against iCode 0.39.0 at `f2edd1df`. Extract the ZIP into `~/.chrys/extensions/` (Windows `%APPDATA%/chrys/extensions/`) so that `compass/__init__.py` sits directly below that directory. Install trusted code only. Avoid duplicate Python entry points or files named compass. Restart iCode and enable compass under the agent's Tools → Extensions. Recheck compatibility after host upgrades because some internal Python types are still used.

All maintenance requests, including short checks, use the 0076 client path when the saved active profile matches the callback provider and model ID. Session overrides that mismatch the saved selection block this path. Without a resolvable saved profile, the limited callback path remains available. To select a specific endpoint, set `extension-data/compass/maintenance-profile.txt` in the user configuration directory to an existing model YAML ID and restart. This explicitly overrides automatic selection for all maintenance calls. These calls may send task and tool evidence to that provider, incur separate charges and are outside callback usage reporting.

Briefs arrive in model context. A normal text reply triggers best-effort closing. Slow checks can resume at a later tool or turn, so interruption may leave work pending. Use `review_compass_brief` before completion. The read-only command above accepts the session directory containing `extension-data/`. No custom slash commands or TUI panel are installed.
