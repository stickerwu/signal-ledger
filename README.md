<p align="center">
  <img src="assets/readme/overview.svg" width="100%" alt="Signal Ledger · 在本机对比模型指纹，追踪不同渠道的候选变化">
</p>

<p align="center">
  <a href="https://github.com/stickerwu/signal-ledger/releases/tag/v0.1.2"><b>GitHub 下载</b></a> · <a href="https://gitee.com/stickerwu/signal-ledger/releases/tag/v0.1.2"><b>Gitee 下载</b></a> · <a href="docs/build.md">源码构建</a> · <a href="https://github.com/stickerwu/signal-ledger">GitHub</a> · <a href="https://gitee.com/stickerwu/signal-ledger">Gitee</a>
</p>

**Signal Ledger** 是一款本地模型指纹观测工具。把同一个模型放到不同渠道一起测，沿时间线查看每轮最匹配的候选、概率和原始回答。可以临时对比一次，也可以只在线路异常时提高检测频率。

![看板演示：同一个模型在三个模拟渠道上分别显示与预期一致、疑似不一致和结果不确定](assets/readme/dashboard.png)

*界面使用模拟数据。点击时间线的「展开逐次匹配」，可查看每轮的前三名候选和判定依据。*

## 开始第一次检测

1. **接入模型。** 默认从本机 Magpie 的 `127.0.0.1:3425/v1/models` 读取线路。没有 Magpie 也可以在「供应商 → 添加供应商」填写接口地址、协议、密钥和模型 ID，每行一个模型。保存供应商不会发起检测。
2. **选择线路。** 在「临时检测」中搜索模型，勾选要比较的渠道。每条线路每轮最多发送 3 个请求，开始前会显示总数。使用对应账号的额度，临时结果写入本机历史，不加入定时计划。
3. **查看依据。** 在「模型观测」中缩放时间线、展开逐次匹配；从「线路与历史 → 变化历史」查看单次探针，或在「临时检测 → 检测历史」重选线路。历史可导出为 JSON。

侧栏直接切换各工作页。模型选择、搜索和未保存的设置会在切页时保留。进入「异常与恢复」可按状态筛选最近 100 条事件，点「查看探针」核对当时的结果。

**选哪个渠道？** 在「模型观测 → 速度对比」按同一个请求模型比较。交互问答看「首字最快」，长文生成看「输出最快」，点任意一行可定位该渠道的时间线。选择时同时核对指纹状态和推理档位。概览中的走势显示同配置、同指纹库下最近最多 24 轮首位候选的匹配概率。

- 首字耗时从发起请求算到收到第一段非空正文，包括网络与等待时间，不把心跳或思考内容算作正文。
- 输出速度按正文流的生成区间计算，单位为 tok/s。优先采用接口返回的用量并扣除已知推理 token；流式估算和缺少可靠计数的结果标记为「≈」。单次整包返回或无法计量时显示「—」。
- 检测中约每 2 秒刷新，完成后取本轮各探针的中位数。临时检测与历史详情也会记录速度，旧记录不补算。速度统计复用指纹请求，不产生额外模型调用。

<details>
<summary>查看渠道速度对比（模拟数据）</summary>

![同一模型按输出速度排序，保留首字耗时和指纹状态](assets/readme/speed.png)

</details>

界面使用 [beui-vue](https://github.com/stickerwu/beui-vue)。按钮和开关音效可在「系统设置 → 常规」中调整并保存，后台检测保持安静。

支持 OpenAI Responses、Chat Completions 和 Anthropic Messages 的流式文本接口。基础地址示例：`https://api.example.com/v1`，缺少 `/v1` 时自动补齐。远程接口须使用 HTTPS，本机回环地址也可使用 HTTP。自定义 Magpie 端口可在启动前设置 `MAGPIE_PORT`。

> **如何读匹配概率？** 它只说明回答与库内候选的匹配程度，不能单独证明模型身份或能力变化。对已收录模型，只有三份回答均有效、评分器采纳且匹配概率达到 90%，才会标为「与预期一致」或「疑似不一致」。

## 按渠道安排检测

首次启动时自动检测关闭。进入「自动检测」选择渠道和模型，保存并开启计划。间隔从上一轮结束时算起，各条线路独立计数。

| 策略 | 示例 | 适用场景 |
| --- | --- | --- |
| 固定间隔 | 每 60 分钟一次，可设 5–1440 分钟 | 控制常规用量 |
| 动态间隔 | 常规 30 分钟 → 疑似不一致后 5 分钟 → 连续 3 次一致后回到 30 分钟 | 异常期间密集复查 |

不确定、失败或样本不足会打断连续恢复计数，单独出现时不会触发加测。手动和临时检测不参与恢复判定。关闭桌面应用会停止该实例的检测，重新打开时恢复已保存的计划。独立网页版有自己的数据目录，避免在两个实例重复开启同一计划。

## 下载与安装 · v0.1.2

按系统和处理器选择一行，从 GitHub 或 Gitee 下载即可。两个下载源的文件相同，已包含本机服务、Node.js 和两套评分器。

| 系统与架构 | GitHub | Gitee |
| --- | --- | --- |
| Windows 10 / 11 · x64 | [EXE](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-windows-x64-setup.exe) | [EXE](https://gitee.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-windows-x64-setup.exe) |
| macOS · Apple Silicon | [ARM64 ZIP](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-macos-arm64.zip) | [ARM64 ZIP](https://gitee.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-macos-arm64.zip) |
| macOS · Intel | [x64 ZIP](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-macos-x64.zip) | [x64 ZIP](https://gitee.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-macos-x64.zip) |
| Ubuntu / WSLg · x64 (x86_64) | [DEB](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-amd64.deb) · [tar.gz](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-x64.tar.gz) | [DEB](https://gitee.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-amd64.deb) · [tar.gz](https://gitee.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-x64.tar.gz) |
| Ubuntu / WSLg · ARM64 (aarch64) | [DEB](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-arm64.deb) · [tar.gz](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-arm64.tar.gz) | [DEB](https://gitee.com/stickerwu/signal-ledger/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-arm64.deb) · 免安装版见 GitHub |
| 文件校验 | [SHA-256 清单](https://github.com/stickerwu/signal-ledger/releases/download/v0.1.2/SHA256SUMS.txt) | [SHA-256 清单](https://gitee.com/stickerwu/signal-ledger/releases/download/v0.1.2/SHA256SUMS.txt) |

- **Windows**：直接运行 EXE，需要 WebView2。安装包未作发行者签名。
- **macOS 13.5+**：解压 ZIP，将 Signal Ledger.app 拖入「应用程序」。应用采用临时签名，未经 Apple 公证。
- **Ubuntu 24.04 / WSL2**：优先安装 DEB，免安装选 tar.gz。需要 WebKitGTK 4.1 和 GTK 3。WSL2 还需 WSLg 或图形会话，无桌面环境可用[网页模式](docs/build.md)。

<details>
<summary>Linux 安装与 WSL2 网络说明</summary>

用 `uname -m` 检查架构。Ubuntu 下用 `sudo apt install ./文件名.deb` 安装，再运行 `signal-ledger`。归档包解压后运行 `./usr/bin/signal-ledger`，保留同目录的两个辅助程序。

WSL2 中的 `127.0.0.1` 通常指向当前 Linux 环境。如果 Magpie 在 Windows 上运行，需要 WSL 的镜像网络能访问该回环端口。也可以在 Linux 环境中运行 Magpie，或直接添加 HTTPS 供应商。

</details>

## 桌面应用更新

从 0.1.1 起，在「系统设置 → 关于与更新」可启用每日检查、立即检查，或切换到 GitHub、Gitee。默认「自动」优先访问 GitHub，连接失败时尝试 Gitee。更新源偏好即时保存，与指纹库的更新开关独立。

**0.1.1 / 0.1.2 用户**：建议保留「自动」或选择 GitHub。这两版客户端可能无法跟随 Gitee 的新下载链接；若只连得上 Gitee，可从上方下载表手动安装。已安装同版本预览包时，也需要手动安装正式包。

有新版本时点击顶栏的「更新」，查看版本说明并确认安装。桌面端验证安装包签名和版本，检测队列空闲后才会开始安装。0.1.0 需先手动安装一次新版。Linux 便携包和网页版仍需手动升级。

维护者只需向 GitHub 推送稳定版标签，工作流就会构建五个平台目标、校验两站附件并更新本页下载链接。详见[发布流程与故障恢复](docs/release.md)。

## 数据与指纹库

- **本机存储。** 桌面端使用系统应用数据目录下的 `io.github.stickerwu.signalledger`，网页版使用项目的 `data/`。Windows 位于 `%APPDATA%`，macOS 位于 `~/Library/Application Support`，Linux 位于 `$XDG_DATA_HOME`（通常为 `~/.local/share`）。
- **密钥。** `providers.local.json` 在 Windows 上使用用户级 DPAPI 保护密钥，macOS 和 Linux 使用权限为 `0600` 的本机明文文件。不要分享数据目录。历史导出包含探针和回答，不包含供应商密钥。
- **更新。** 模型请求发往所选线路。默认每 24 小时从 GitHub 检查 [ModelTrace](https://github.com/xqy2006/ModelTrace) 和 [LM Detector](https://github.com/Ikaleio/lm-detector) 的指纹数据。仅启用通过兼容性检查和本机自检的数据。可在「系统设置 → 指纹库」关闭自动更新、手动检查或回退。

[构建与图标生成](docs/build.md) · [ModelTrace 授权](vendor/MODELTRACE-LICENSE.txt) · [LM Detector 授权](vendor/lm-detector/LICENSE) · [BeUI Vue 授权](ui/BeUI-LICENSE.txt) · [前端依赖说明](ui/THIRD-PARTY-NOTICES.txt) · [Lucide 图标授权](web/icons/LICENSE)

安装包的 `notices` 目录另含随包运行时授权。
