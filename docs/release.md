# 发布桌面版

[下载与安装](../README.md) · [构建脚本](../.github/workflows/desktop.yml) · [Actions 记录](https://github.com/stickerwu/signal-ledger/actions/workflows/desktop.yml)

## 发一个新版本

先将经过审核的改动推到 GitHub 的 main，等待 Desktop builds 中五个平台及汇总检查通过。切换到要发布的提交，用一个尚未用过、比当前稳定版更高的标签。例如：

```sh
git tag -a v0.1.2 -m "Signal Ledger 0.1.2"
git push origin v0.1.2
```

只需推到 GitHub。标签采用 vX.Y.Z，三个数字各在 0–65535 之间，不带多余前导零或预发布后缀。构建会将标签版本写入临时工作区的 npm、Cargo、Tauri 配置和锁文件。普通 main 推送、手动运行只构建和校验，不发布，也不加载发布环境的凭据。

1. 确认标签指向 main 历史中的提交，拒绝版本倒退。分别在 Windows x64、macOS Intel / Apple Silicon、Linux x64 / ARM64 上测试，启动隔离的窗口和辅助进程。WSLg 使用对应架构的 Linux 包。
2. 汇总七个手动安装文件和两个 macOS 应用更新归档，检查版本、架构、内容、授权和 SHA-256。五个安装更新包分别签名并验签。
3. 将同一标签同步到 Gitee；GitHub 草稿中的附件核对成功后公开，Gitee 上传同一份文件并重新下载比对。每站应有九个包和一份校验清单。
4. 两站均验证完成后，在最新 main 上一次提交 README 下载地址和两份更新清单，正常推送至 GitHub 与 Gitee。发布者本地执行 `git pull --ff-only origin main` 获取该提交。

## 一次性配置

此工作流限定 stickerwu/signal-ledger。仓库需启用 GitHub Actions，允许发布作业写入仓库内容并推送 main。创建 desktop-release 环境，只允许符合 `v*.*.*` 的版本标签部署。在该环境使用 Actions Secrets 设置：

- `GITEE_ACCESS_TOKEN`：能推送镜像仓库、创建标签、维护 Release 及附件的授权。不要将它设置为前端环境变量或填入仓库地址。
- `TAURI_SIGNING_PRIVATE_KEY`：与 [桌面配置](../src-tauri/tauri.conf.json) 中公钥配套的 Tauri 更新签名私钥内容。签名器使用空密码的 CI 密钥，密钥只注入签名步骤。另行保管受保护的备份。不要随意更换公钥，否则现有客户端将拒绝更新。

GitHub Release 使用作业临时令牌。应用和更新清单不包含发布凭据。首次从 0.1.0 升级需手动安装，之后在「系统设置 → 关于与更新」选择自动、GitHub 或 Gitee。签名校验独立于操作系统的发布者签名或 Apple 公证。

## 失败和重试

- 构建失败：在 Actions 查看失败平台，排除环境问题后只重跑失败任务。已发布版本不可移动标签或覆盖文件。若需要修改代码，请创建更高版本。
- 部分同步失败：两个平台无法原子发布。可能已有一站上线而 README 仍指向旧版。修复权限、网络或附件配额后，在**原工作流的同一次运行**中只重跑失败的 publish 作业。保留期 30 天。不要重打同一版本，重打包可能导致字节差异。
- 若文件或摘要不一致，流程会停止，不能用远端文件替换本次构建去签名。若 main 有并行提交，先核对分支历史和两站发布状态，修复后重跑。流程不会强制覆盖分支。
- 安装包有问题时，新版本号发布修复，不将更新清单指回旧版本。客户端只接受版本更高、目标平台匹配且通过签名验证的包。
