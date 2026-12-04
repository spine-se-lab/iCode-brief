# Compass 插件包预览版

版本：0.2.15-preview.1。按《iCode Plugin / Bundle 设计方案》v6.4 第四节整理的作者包。

## 这版提供什么

- `icode.plugin.yaml`：声明 Python extension 和 `/compass` 文本 shortcut。
- `extensions/compass/__init__.py`：导出既有四个工具，以及明确的初始化函数 `prepare`。
- `extensions/compass/implementation/`：完整 Compass 实现；内部采用相对 import，不注册全局 `compass` 别名，不改 `sys.path`。
- `shortcuts/compass.md`：现有文本命令原文。
- `extensions/compass/source-map.json`：开发源码与打包文件的逐文件摘要，便于核对。

需求解析、维护门槛、Claim/Evidence、Prompt、Brief 渲染、预算、review、失败记录和交付策略沿用当前实现。包含 0046 的阅读说明迁入 system prompt 和可见版本头移除。没有新增解题算法或重新设计数据库。

运行包不包含 `provenance.json`，启动不再依赖源码校验清单。源码一致性在开发构建和测试阶段检查；业务历史仍按原有格式保存和恢复。

原闲置 OpenRouter 专用配置及直连客户端已删除。插件维护调用使用宿主传入的模型配置，经 `interactive_model.SelectedModel` 适配；本次不改变该调用逻辑，仍可使用宿主配置的 OpenRouter 模型。

## 可以加载文件，不等于宿主已自动接通

指导文档标明 Plugin / Bundle 是待实现设计；当前 iCode 0.37 的普通 Extension API 只公开工具、context 和工具 hooks，没有自动调用本包 `prepare` 的契约，也没有供本包注册 TUI 弹窗的通用入口。

因此这是**作者包和适配验证版本**，不是已经在官方 Plugin 安装器中端到端验收的发布版。`x-compass-integration` 只是说明性元数据，不会执行初始化。不要把 manifest 声明或源码导入成功当作自动维护/交付已启用。

宿主集成方需在主 agent 装配时：

1. 加载本组件的 `extension`，按实际绑定的扩展 ID 装配工具、contexts 和 hooks。
2. 调用同一模块的 `await prepare(model, extensions, prepared, report_usage, origin, extension_id=resolved_id)`。
3. 将返回的 ContextProvider 加入主 agent；它负责回复采集、system instructions 和既有 Brief 中间件注册。`prepared` 继续负责关闭资源，不能只注册工具而漏掉该步骤。
4. 若提供 `/compass status` 弹窗，另对接 `implementation.adapters.icode.tui.command` 的既有处理器。shortcut 本身不注册弹窗。

`prepare` 是 Compass 的集成接口，不是声称已存在的 iCode Bundle 回调。本包不会 monkey-patch builder、扫描其他会话或改宿主环境。两个交付模式仍由现有 `compass.json` 的 `delivery_mode` 控制。

## 状态和升级

数据使用宿主传入的 `session_data_dir`，不写只读插件目录。扩展身份从 `compass` 变为包限定身份后，宿主可能分配新目录；这不代表旧数据被删除或自动搬迁。继续旧会话前，应由宿主明确提供原目录或完成经确认的数据迁移。本版本不自动复制、重命名或删除旧历史。

保留现有用户级 `compass.json` 配置读取方式。单独绑定模型、全局/工作目录配置隔离和新数据库设计均不在本次整理范围内。

## 兼容与使用边界

使用宿主已具备的 Python 3.14 及 iCode 0.37 依赖；不自动安装依赖。adapter 仍有 iCode 内部类型依赖，需按实际宿主版本验收。TUI 和原生无头模式需走同一初始化入口。

包不含凭据、会话数据、实验日志、官方验证材料、隐藏测试或安装补丁。版权声明保留在各源文件内；本预览包不额外授予源文件之外的许可。
