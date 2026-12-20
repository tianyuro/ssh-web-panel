# 大肥鱼ssh（SSH Web Panel）部署说明

- 访问地址：https://ssh-web.cc.cd
- 服务器：阿里云 ECS 8.137.199.97 / Ubuntu 22.04

## 功能
- 邮箱密码注册 / 登录，另预留 GitHub OAuth 登录（配置 Client ID / Secret 后启用）
- 添加自己的服务器（SSH 密码或私钥），添加时自动测试连接
- 服务器概览：主机名、系统、Nginx 版本/状态、运行时间、磁盘、root/sudo 状态
- Nginx 配置管理：读取/编辑 `nginx.conf`、`conf.d/*.conf`、`sites-available/*`，保存前自动 `nginx -t`，失败自动回滚；支持站点启用/停用和重载
- 网站目录自动初始化：创建 `/var/www/<站点名>` + 默认 `index.html`，可选生成 Nginx 静态站点配置并启用
- 文件管理：浏览、在线编辑文本文件、上传文件（多选）、新建文件夹/文件、删除（限制在 `/var/www`、`/srv`、`/tmp`）
- 端口放行：自动识别 `ufw` / `firewalld` 并添加规则；云安全组需在云控制台单独放行

## 目录与进程
```
/var/www/ops-panel/
├── app.py              # Flask 后端
├── static/index.html   # 前端
├── panel.db            # 用户 + 加密后的服务器凭据
└── venv/
```
- systemd 服务：`ops-panel`，gunicorn 127.0.0.1:8002
- Nginx 反代：`/etc/nginx/sites-available/ssh-web`，HTTPS 证书 Let's Encrypt
- 环境变量：`/etc/ops-panel.env`（600，root）
  - `PANEL_SECRET_KEY`：会话签名
  - `PANEL_FERNET_KEY`：服务器密码/私钥的加密密钥
  - `GITHUB_CLIENT_ID`、`GITHUB_CLIENT_SECRET`、`GITHUB_REDIRECT_URI`

## GitHub OAuth 启用方式
1. 登录 GitHub → Settings → Developer settings → OAuth Apps → New OAuth App
2. Homepage URL：`https://ssh-web.cc.cd`
3. Authorization callback URL：`https://ssh-web.cc.cd/auth/github/callback`
4. 创建后把 Client ID / Client Secret 填到 `/etc/ops-panel.env`：
   ```
   GITHUB_CLIENT_ID=你的clientid
   GITHUB_CLIENT_SECRET=你的secret
   GITHUB_REDIRECT_URI=https://ssh-web.cc.cd/auth/github/callback
   ```
5. `systemctl restart ops-panel`，登录页会出现 GitHub 登录按钮

## 常用命令
```bash
systemctl status ops-panel
systemctl restart ops-panel
journalctl -u ops-panel -f
systemctl status nginx postfix dovecot webmail dafeiyu
```
- 重置全部面板数据：`rm /var/www/ops-panel/panel.db && systemctl restart ops-panel`
- 修改面板域名：改 Nginx 站点和 `PANEL_PUBLIC_URL`、GitHub 回调 URL 并重签证书

## 安全说明
- 服务器密码/私钥使用 Fernet（AES + HMAC）加密后存 SQLite，不通过接口返回明文
- SSH 首次连接自动信任主机指纹，建议确认服务器地址正确，优先使用 SSH 密钥
- 非 root 用户需具备免密 sudo 才能做 Nginx/端口等管理操作
- 文件删除只允许 `/var/www`、`/srv`、`/tmp` 下；Nginx 配置编辑限制在 `/etc/nginx` 特定路径
- 面板账号注册目前公开且无邮箱验证/限流，正式运营前建议增加验证码或邀请码
- 云服务器安全组端口无法通过 SSH 控制，需在阿里云/腾讯云控制台手动放行
