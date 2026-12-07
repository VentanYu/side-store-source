# 自用侧载源

SideStore / AltStore 自动更新的个人侧载源，自动从上游 GitHub Release 同步 `.ipa` 元数据。

## 1. 订阅源地址

在 SideStore 或 AltStore 的 Sources 页面添加：

```text
https://ventanyu.github.io/side-store-source/source.json
```

## 2. 收录应用列表

| 应用名称 | 开发者 | 简介 | 上游仓库 |
| :--- | :--- | :--- | :--- |
| **Animeko** | open-ani | 一站式弹幕追番平台 | [open-ani/animeko](https://github.com/open-ani/animeko) |
| **Hitode** | hitode-project | 在 iPhone / iPad 上运行 Windows 视觉小说 | [hitode-project/hitode](https://github.com/hitode-project/hitode) |
| **Madeira** | willfaust | 在 iOS 上运行 x86-64 Windows PC 游戏 | [willfaust/Madeira](https://github.com/willfaust/Madeira) |
| **Kazumi** | LinkPass | 原生 SwiftUI 番剧采集与在线观看 | [LinkPass888/Kazumi-Swift](https://github.com/LinkPass888/Kazumi-Swift) |

> 说明：
> - 同步脚本只跳过 draft，**不排除 prerelease**，因此上游发布 beta 时源里也会更新到 beta。
> - **Hitode** 收录普通 `ios.ipa`（非 TrollStore 版），需要 iOS 16.2+、A12 及以上设备，JIT 需配合 StikDebug。
> - **Madeira** 的 IPA 最低系统版本为 iOS 18.0，但实际运行要求 iOS 26+，且需要 JIT（StikDebug 或内置 StikJIT）；源配置中声明了 JIT / 内存相关 entitlements。
> - **Kazumi** 为原生 SwiftUI 重写版（`LinkPass888/Kazumi-Swift`，Bundle ID `com.linkpass.kazumi`），使用 `_no_sign` 的未签名 IPA，需要 iOS 26+。
> - 应用图标与 `.ipa` 下载地址在生成 `source.json` 时会优先替换为可用的 GitHub 镜像前缀；镜像全部不可用时自动回退上游原地址。

## 3. GitHub Pages 配置

Actions 每 6 小时运行一次，抓取上游最新 Release 并提交 `source.json`。首次使用时在仓库设置中启用 Pages：

1. Settings → Pages
2. Source 选择 **Deploy from a branch**
3. Branch 选择 `main`，目录选择 `/ (root)`

启用后订阅源地址可用：

```text
https://ventanyu.github.io/side-store-source/source.json
```

## 4. 本地开发与环境管理

本项目使用 [uv](https://github.com/astral-sh/uv) 进行 Python 环境与依赖管理。

```bash
# 同步并安装依赖
uv sync

# 手动执行源数据同步
uv run scripts/sync_source.py
```

### 添加新应用

在 `config/apps.json` 中追加应用配置对象即可：

```json
{
  "name": "AppName",
  "bundleIdentifier": "com.example.app",
  "developerName": "Developer",
  "repo": "owner/repo",
  "assetPattern": ".*\\.ipa$",
  "iconURL": "https://raw.githubusercontent.com/owner/repo/main/path/to/icon.png",
  "tintColor": "007AFF",
  "subtitle": "副标题",
  "localizedDescription": "应用介绍",
  "minOSVersion": "16.0"
}
```

- `assetPattern`：Release 资产的匹配正则，需精确到要安装的 `.ipa`。
- `versionPattern`（可选）：从 tag / 资产名提取版本号的正则，默认为 `x.y` 或 `x.y.z`。
- `minOSVersion`（可选）：写入应用及每个版本的最低系统版本。
- `appPermissions`（可选）：需要 JIT、内存等 entitlements 的应用在此声明。

`iconURL` 直接填写上游仓库图标的绝对地址（`raw.githubusercontent.com`），与上游保持同步；镜像替换在生成 `source.json` 时自动完成，无需写进配置。

### GitHub 镜像配置

`config/mirrors.json` 按优先级维护镜像前缀：

```json
{
  "mirrors": [
    "https://ghfast.top/",
    "https://gh-proxy.com/",
    "https://ghproxy.net/"
  ]
}
```

每次同步时，脚本会分别用本次数据中的一个 `raw` 图标地址和一个 `release` 附件地址探测镜像，只发送 1 字节的 Range 请求（失败时回退 HEAD），不会下载完整文件：

- `raw` 与 `release` 各自独立选出第一个可用的镜像，互不影响。
- 选中后批量替换所有 `raw.githubusercontent.com` 图标地址和 `github.com/.../releases/download/...` 下载地址（含历史版本）。
- 某一类镜像全部不可用时，该类保留原始 GitHub 地址。
- `$schema`、`website` 等元数据链接不做镜像替换。

## 5. 自动化机制

- **定时同步**：GitHub Actions 每 6 小时运行 `scripts/sync_source.py`，拉取上游 Release 中的 `.ipa` 元数据并生成 `source.json`。
- **即时同步**：推送到 `main` 且改动 `scripts/**`、`config/**` 或 workflow 文件时会立即触发一次同步，无需等待定时任务。
- **镜像加速**：生成时探测可用镜像并批量替换图标与下载地址，全部不可用则回退原地址。
- **静态部署**：通过 GitHub Pages 分发 `source.json`，提供稳定的订阅接口。
