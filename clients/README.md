# 客户端构建

这里包含大肥鱼ssh面板（https://ssh-web.cc.cd）的三个客户端：

| 目录 | 产物 | 要求 |
|---|---|---|
| `android/` | 签名 APK | 最低 Android 7.0（API 24） |
| `windows/` | Windows 客户端 zip（内含 exe） | Windows 7 SP1 及以上，x64 / ia32 两个包 |
| `ios/` | 未签名 IPA | iOS 14.0+（需自行重签或用 AltStore/Sideloadly 安装） |

## 说明

- 应用名称统一为 **大肥鱼ssh**；Android APK 包名为 `com.dafeiyussh.opspanel`，iOS Bundle ID 同为 `com.dafeiyussh.opspanel`，Windows 可执行文件为 `大肥鱼ssh.exe`。
- APK 使用 WebView 承载面板，已处理：
  - `onShowFileChooser` 文件上传
  - Cookie / DOM Storage / 第三方登录 Cookie
  - 内置 ISRG Root X1 根证书，兼容 Android 7.0 的 Let's Encrypt 证书
  - 仅对 `ssh-web.cc.cd` 的 SSL 校验失败做兜底放行
- Windows 客户端使用 Electron 22.3.27（Electron 23 起不再支持 Windows 7），把 Node/Chromium 一并打包，不需要目标机器安装任何开发环境。
- iOS 产物没有 Apple 开发者证书，所以是**未签名 IPA**；普通 iPhone 不能直接安装，需要：
  - 用 AltStore/Sideloadly 等工具重签后安装，或
  - 用你自己的 Apple Developer 证书重新签名。
- Android 签名 keystore 与密码保存在 GitHub Actions Secrets 中，不提交到仓库。

## 构建

推送到 `main` 且修改了 `clients/**` 或 `.github/workflows/build-clients.yml` 时，GitHub Actions 会自动构建三个平台的产物。
