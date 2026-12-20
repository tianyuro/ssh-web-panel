# 大肥鱼云运维 Windows 客户端

- 使用 Electron 22.3.27 打包，支持 Windows 7 SP1 及以上（建议 64 位；同时提供 32 位包）。
- 运行 `DafeiyuOps.exe` 即可，不需要安装 Node.js 或其他编程环境。
- 首次打开需要联网访问 https://ssh-web.cc.cd 。
- Windows 7 建议先安装系统更新，保证根证书和 TLS 支持正常。

## 构建

```bash
npm install
npx electron-packager . DafeiyuOps --platform=win32 --arch=x64 --out=dist-x64 --overwrite --asar --icon=build/icon.ico --app-version=1.0.0
npx electron-packager . DafeiyuOps --platform=win32 --arch=ia32 --out=dist-x86 --overwrite --asar --icon=build/icon.ico --app-version=1.0.0
```
