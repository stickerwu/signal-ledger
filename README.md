# Signal Ledger

用同一套模型指纹方法对比多个渠道，跟踪每轮最接近的候选、匹配概率和稳定性。Tauri 2 桌面端随包提供本机服务、Node.js 和两套评分器，检测计划与历史保存在当前电脑上。

[GitHub](https://github.com/stickerwu/signal-ledger) · [Gitee](https://gitee.com/stickerwu/signal-ledger) · [各平台构建](https://github.com/stickerwu/signal-ledger/actions/workflows/desktop.yml)

## 第一次使用

1. 打开应用，它会从本机 Magpie 的 `http://127.0.0.1:3425/v1/models` 读取可用渠道。首次启动没有选中的模型，自动检测关闭。自定义 Magpie 端口可在启动前设置 `MAGPIE_PORT`。
2. 使用其他服务时，打开「供应商 → 添加供应商」，填写名称、基础地址、协议、模型 ID 和需要的 API 密钥。一个模型 ID 占一行。基础地址可写 `https://api.example.com/v1`，路径缺少 `/v1` 时会自动补上。支持 OpenAI Responses、Chat Completions 和 Anthropic Messages 的流式文本输出。远程服务使用 HTTPS，本机回环也支持 HTTP。没有安装 Magpie 时仍可使用自定义供应商。
3. 在「临时检测」中勾选模型，核对预计请求数后开始。临时任务只运行一次，历史可以复查。若要长期观测，请在「自动检测」中选择线路、保存计划并开启自动检测。每个模型每轮最多发送 3 条探针，使用相应账号的额度。
4. 「模型观测」按渠道列出最新判定、实际间隔和下次时间。时间线支持缩放、移动、筛选和逐次展开。点击某轮可以查看前三名、未采纳原因及原始探针。历史可导出为 JSON。

**匹配概率只用于比较指纹库中的候选。** 指纹结果受采样、推理设置和库覆盖范围影响，无法单独证明模型身份或能力变化。已收录模型须满足三份有效回答、评分器采纳和至少 90% 匹配概率，才会标为一致或疑似不一致。未收录或不确定的结果单独展示。

## 定时策略

固定间隔为 5–1440 分钟，可以按渠道覆盖默认值。动态策略支持常规间隔、异常间隔、连续恢复次数。例如设置 30 / 5 / 3 后，某条线路首次出现可靠的疑似不一致，下一轮间隔缩短至 5 分钟。连续三次一致后回到 30 分钟。不确定、失败或有效样本不足会打断连续计数，单独出现时不会启动加测。不同模型独立计数，手动与临时检测不参与恢复判定。每轮结束后开始计时。

关闭桌面应用会结束它启动的本机服务，重新打开时恢复已保存的计划。后台运行的独立网页版有自己的数据目录。避免同时在两个实例中为同一模型启用自动计划。

## 安装与构建

从 GitHub Actions 的一次成功构建下载对应架构的制品。GitHub 下载构建制品需要登录。自动构建使用原生平台工具链，Windows 安装包未作发行者签名，macOS 包仅作本机签名，未进行 Apple 公证。

| 平台 | 构建目标与运行要求 |
| --- | --- |
| Windows 10/11 x64 | NSIS 当前用户安装包，使用 WebView2 |
| macOS 13.5+ | Apple Silicon、Intel 分别构建，解压后打开 Signal Ledger.app |
| Linux | Ubuntu 24.04 x64 或 ARM64 的 deb 和 tar.gz，需要 WebKitGTK 4.1 和 GTK 3 |
| WSL2 | 选对应 Linux 架构的包。图形窗口需要 WSLg 或可用的图形会话。无桌面环境可用下面的网页模式 |

WSL2 中的 `127.0.0.1` 指向当前 Linux 环境。若 Magpie 在 Windows 上运行，需要现有的镜像网络能访问该回环端口，也可以在相同 Linux 环境提供兼容接口。在 WSL 中用 `uname -m` 查看架构。Ubuntu 下用 `sudo apt install ./文件名.deb` 安装，再运行 `signal-ledger`。归档包解压后运行 `./usr/bin/signal-ledger`，保留同目录的两个可执行文件。

### 从源码运行

准备 Python 3.11+、官方独立版 Node.js 22 或 24、Rust stable 与 [Tauri 系统依赖](https://v2.tauri.app/start/prerequisites/)。Windows 需要 MSVC Build Tools，macOS 需要 Xcode 命令行工具，Linux 构建依赖可查看 [工作流](.github/workflows/desktop.yml)。使用原生架构的 Python、Node 和 Rust。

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

### 验证

```sh
npm run typecheck
npm run build
npm test
python -m unittest discover -s tests -q
npm run desktop:prepare
cargo test --locked --release --manifest-path src-tauri/Cargo.toml
```

## 数据、密钥和外部连接

桌面应用只在回环地址的临时端口启动 HTTP 服务。目录标识为 `io.github.stickerwu.signalledger`，位于 Windows 的 %APPDATA%、macOS 的 ~/Library/Application Support 或 Linux 的 $XDG_DATA_HOME（通常为 ~/.local/share）。网页版默认用项目内的 data/。供应商设置保存在 providers.local.json，Windows 使用用户级 DPAPI 保护密钥，macOS 与 Linux 使用仅当前用户可读写的 0600 文件，密钥在该文件内以明文保存。请勿分享数据目录。历史导出包含探针内容与响应，供应商密钥不会加入导出。

模型探针发往所选线路。默认每 24 小时通过 GitHub 检查 [ModelTrace](https://github.com/xqy2006/ModelTrace) 和 [LM Detector](https://github.com/Ikaleio/lm-detector) 的指纹库更新。只采用兼容性校验和本机自检通过的数据，评分算法变化时保留上一个兼容版本。可在「系统设置 → 指纹库」关闭自动更新、手动检查或回退。

[ModelTrace 授权](vendor/MODELTRACE-LICENSE.txt) · [LM Detector 授权](vendor/lm-detector/LICENSE) · [EasyUI 授权](ui/easyui/LICENSE) · [前端依赖说明](ui/THIRD-PARTY-NOTICES.txt) · [图标授权](web/icons/LICENSE)。安装包的 notices 目录另含随包运行时授权。
