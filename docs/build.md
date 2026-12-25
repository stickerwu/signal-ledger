# 从源码构建 Signal Ledger

[返回项目首页](../README.md) · [持续构建](../.github/workflows/desktop.yml)

在对应系统和架构的原生环境里构建。打包脚本检查当前 Python、Node.js 与 Rust 的目标架构，避免把其他平台的辅助程序带进安装包。

准备 Python 3.11+、官方独立版 Node.js 22 或 24、Rust stable 与 [Tauri 系统依赖](https://v2.tauri.app/start/prerequisites/)。Windows 需要 MSVC Build Tools，macOS 需要 Xcode 命令行工具，Linux 构建依赖可查看 [工作流](../.github/workflows/desktop.yml)。使用原生架构的 Python、Node 和 Rust。

```sh
npm ci
python -m venv .venv
# Windows 使用 .venv/Scripts/python.exe 代替 .venv/bin/python
.venv/bin/python -m pip install -r requirements-desktop.txt
npm run desktop:dev
```

在没有 `python` 命令的平台可使用 `python3`。打包命令会先构建前端、收集授权文本、冻结本机服务并对两套评分器做离线检查。产物位于 `src-tauri/target/release/bundle/`。

```sh
# 只运行当前平台对应的命令
npm run desktop:build -- --bundles nsis -- --locked
npm run desktop:build -- --bundles app -- --locked
npm run desktop:build -- --bundles deb -- --locked
```

只使用网页版时，执行 `npm ci`、`npm run build` 和 `python run.py`，打开终端显示的本机地址。网页模式需要保留运行中的 Python 和 Node，按 Ctrl+C 停止。Windows 也可用 Start.cmd 和 Stop.cmd 管理网页版。

## 验证

```sh
npm run typecheck
npm run build
npm test
python -m unittest discover -s tests -q
npm run desktop:prepare
cargo test --locked --release --manifest-path src-tauri/Cargo.toml
```

## 图标与启动页

[通用图标](../desktop/icon.svg)用于 Windows、Linux 和启动页。[macOS 母版](../desktop/icon-macos.svg)留出 Dock 边距。[小尺寸标志](../web/favicon.svg)用于浏览器标签和看板导航。三份文件保留相同的采样点和 S 形波线。

修改矢量文件后执行 `npm run desktop:icons`。它会用项目锁定的 Tauri CLI 生成 Windows 多尺寸 ICO、macOS ICNS 和 Linux PNG，保存在 [src-tauri/icons](../src-tauri/icons)。打包前也会自动执行。Windows 安装器和卸载器共用该 ICO，WSLg 使用 Linux 版本。

运行 `npm run desktop:prepare` 时会检查资源和指纹库的完整性。工作流在 Windows、macOS 和 Linux 原生环境启动打包的服务并验证窗口加载。Linux 使用 Xvfb，不等同于在每一种 WSLg 环境中实测。
