在一台电脑上比较不同渠道的模型指纹。首次启动默认读取本机 Magpie，也可添加自定义供应商。自动检测默认关闭。

新版采用 BeUI 工作区。临时检测、自动检测、供应商和设置都能从主导航直接进入，切页时保留选择与草稿。可从异常记录打开对应探针，返回后继续查看原来的筛选结果。Windows 启动页与主界面使用同一套窗口按钮，避免加载时短暂出现系统标题栏。

### 下载桌面版

| 系统 | 文件名末尾 | 使用方式 |
| --- | --- | --- |
| Windows 10 / 11 x64 | `windows-x64-setup.exe` | 直接运行，需要 WebView2 |
| macOS 13.5+ · Apple Silicon | `macos-arm64.zip` | 解压后拖到「应用程序」 |
| macOS 13.5+ · Intel | `macos-x64.zip` | 同上 |
| Ubuntu 24.04 / WSLg · x64 | `linux-amd64.deb` 或 `linux-x64.tar.gz` | 安装 DEB，或解压运行 |
| Ubuntu 24.04 / WSLg · ARM64 | `linux-arm64.deb` 或 `linux-arm64.tar.gz` | 同上 |

两个下载源使用同一份 `SHA256SUMS.txt`。Mac 手动安装选 ZIP；两份 `.app.tar.gz` 供应用内更新使用。Windows 安装器未作发行者签名，macOS 应用采用临时签名，未经 Apple 公证。Linux 需要 WebKitGTK 4.1、GTK 3 和图形会话。

### 使用与更新

在「临时检测」选择线路，每个模型每轮最多发出 3 次请求。长期监测可配置固定间隔或异常加测。匹配结果为指纹线索，不能单独证明模型身份。

在「系统设置 → 关于与更新」选择自动、GitHub 或 Gitee。应用更新包在安装前校验签名和版本，和模型指纹库的同步设置相互独立。
