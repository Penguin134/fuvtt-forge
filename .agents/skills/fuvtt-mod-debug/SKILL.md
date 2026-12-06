---
name: fuvtt-mod-debug
description: 在当前 fuvtt-forge 项目中编译、测试和调试 Fu vtt MOD，使用闭源客户端、共享 SDK、隔离 Godot 探针和隐藏窗口截图，无需官方源码。适用于插件构建验证、UI/3D 面板调试和客户端更新后的兼容检查。
---

# Fu vtt MOD 无源码调试

仅作用于本仓库。先读取目标插件的局部指引，复用 `shared/tools/fuvtt_cli.py` 和相关测试；不要求获取官方源码，不把历史源码文档当作当前客户端实证。

## 环境

- 从未入库的 `.env.local` 读取 `GODOT_BIN`、`FUVTT_INSTALL_DIR`、`BUILD_DIR`、`CACHE_DIR`，不打印整个配置。`FUS_REPO_DIR` / `FUS_SOURCE_REF` 在本流程不使用，可留空，不填占位符。
- Windows 客户端配完整的 Windows Godot 控制台版，保留 `GodotSharp`。记录实际引擎、客户端版本，不把仓库旧基线当作当前版本。
- WSL 编辑代码，Windows 路径配置与 `--ui-wid` 由 Windows Python 执行，优先 Windows MCP。Interop 出现 `UtilBindVsockAnyPort` / `socket failed` 后本轮不再重试。
- Godot 子进程设置 `CREATE_NO_WINDOW`，遵守根指引的沙箱约束；工具没有沙箱开关时不虚构参数。证据在 `build/<mod>/`，缓存和契约快照在 `.cache/`。

## 按变更范围执行

从仓库根目录执行，替换 `<mod>` 和测试文件名；无需每次都跑全仓。

```text
python -B shared/tools/fuvtt_cli.py validate <mod>
python -B shared/tools/fuvtt_cli.py build <mod>
python -B -m unittest discover -s shared/tools/tests -p test_<相关套件>.py -v
python -B shared/tools/fuvtt_cli.py verify-host <mod>
```

- `validate` / `build` 验证清单和包；纯 ZIP 构建成功不代表 GDScript 编译通过。`verify-host` 才会启动 Godot 编译、执行探针。
- 不传 `--fus-repo` 的 `verify-host` 使用宿主测试替身，不能宣称验证了当前闭源客户端的完整行为。
- 面板测试应从实际构建包加载资源，覆盖挂载绑定、激活/停用、可见性、交互与释放；复用已有相关测试，不为文案或可逆小改动增加镜像测试。
- 自建多帧探针使用 `--quit-after <N>` 并显式退出；单帧 `--quit` 探针内不等待 `process_frame`。
- 失败先查日志与版本差异；缺依赖或引擎就报告缺项，不安装依赖绕过。`skipped` 单列，不能计为通过。Windows MCP 不显示 unittest 输出时检查生成日志，或让测试运行器将结果写到 stdout。

## UI / 3D 取证

```text
python -B shared/tools/fuvtt_cli.py verify-host <mod> --ui-wid
```

复用 `win32_wid_host.py` 的隐藏父窗口和消息泵，移除 `--headless`，以 `--wid`、`gl_compatibility`、Dummy 音频渲染。检查日志、截图和焦点遥测。

**通用探针可能只检查侧栏注册后就释放面板，截图可能只有背景。** 必须确认目标 UI 确实入镜，不能仅凭 PNG 存在或探针 PASS 判断视觉通过。

独立 `Control` 面板不依赖宿主全局类时，先由插件测试准备 `build/<mod>/` 内的预览项目，再运行：

```text
python -B .agents/skills/fuvtt-mod-debug/scripts/render_panel.py <mod> --project build/<mod>/<预览项目目录> --scene res://mods/<plugin_id>/<面板>.tscn
```

脚本读取同一配置，输出 `build/<mod>/panel_render/<run>/` 下的 PNG、日志和 JSON；默认窗口 640×640，可传 `--width` / `--height`。布局稳定后重新限尺寸，越界即失败。它只证明独立面板渲染，不证明宿主主题、权限或网络正确。截图仍需目视核查；展示前遵守会话图片限额。

断点调试使用 Windows Godot 编辑器中的 Debugger / Remote Inspector。预览是生成副本，正式修改保存在 `mods/<mod>/`；不假设能给 Steam 发布版附加断点调试器。

## 客户端与资源

首次联调、客户端更新或涉及宿主 API 时，按 `$fus-contract-lookup` 核对客户端：

```text
python -B shared/tools/fuvtt_cli.py inspect-client --source steam
```

需要刷新提取物时才加 `--extract`。缺源码不阻塞；指纹变化不能直接推断 API 签名或兼容性。

- UI 经 `ExtensionContext` 槽位挂载；外置模块注册暂存期的浮窗延迟挂载。停用时撤回订阅、节点和提供者引用，避免强引用环。
- 实时 UI 用 `fu_runtime`；`local_only` 不注册网络槽位。共享玩法走世界模块的动作校验、投影与持久化，本地节点变化和 Hook 不会自动同步。
- 纯 ZIP 不自动收集 `.godot/imported`；GLB 等模型需验证运行时加载或 PCK 导入产物打包，不能以编辑器显示代替包内加载测试。

## 客户端验收与交付

安装、实际挂载、主题、权限、联机和存档行为最终依靠闭源客户端实测。默认不启动或操作用户对局，不读私人存档；未执行项明确列为未验证。安装/更新只在已授权范围执行，不直接改已安装包。

按需使用 `serve`；端口冲突先检查后换端口，不能把某次可用端口当作永久空闲。模块更新若提示重启，遵循客户端提示。

报告实际版本、构建包、执行并通过的检查、跳过/失败项、实际 UI 截图与剩余验证边界。分别描述打包、测试替身、独立渲染和客户端实测，不合并成“全部兼容”。
