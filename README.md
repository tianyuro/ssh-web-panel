# 大肥鱼云运维（SSH Web Panel）

一个基于 **Web + SSH** 的云端运维面板：用户通过浏览器注册 / 登录（邮箱密码或 GitHub OAuth），添加自己的服务器后，经由 SSH 管理 Nginx 配置、网站文件和防火墙端口。

线上地址：<https://ssh-web.cc.cd>

## 功能

- **账号体系**：邮箱密码注册 / 登录；可选 GitHub OAuth 登录
- **服务器管理**：添加自己的服务器（SSH 密码或私钥），保存前自动测试 SSH 连接；凭据加密存储
- **服务器概览**：主机名、系统版本、Nginx 版本与状态、运行时间、磁盘使用、root/sudo 状态
- **Nginx 配置**：读取 / 编辑 / 新增 `nginx.conf`、`conf.d/*.conf`、`sites-available/*`；保存前自动执行 `nginx -t`，校验失败自动回滚；支持站点启用 / 停用和重载
- **网站初始化**：一键创建 `/var/www/<站点名>` 目录 + 默认 `index.html`，可选生成 Nginx 静态站点配置并启用
- **文件管理**：浏览、在线编辑文本文件、新建目录 / 文件、删除、上传文件（支持多选）
- **端口放行**：自动识别 `ufw` / `firewalld` 并添加放行规则
- **权限隔离**：每个用户只能看到和管理自己添加的服务器
- **多端客户端**：`clients/` 下提供 Android APK（最低 Android 7.0）、Windows 7 可用的便携 EXE 和 iOS IPA 的构建工程与 GitHub Actions 工作流

## 技术栈

- Flask 3 + gunicorn + paramiko + cryptography
- SQLite（用户、服务器凭据）
- Nginx 反向代理 + Let's Encrypt
- 前端为单页原生 HTML/CSS/JS，无外部 CDN 依赖

## 目录结构

```
.
├── app.py                        # Flask 后端
├── static/index.html             # 前端页面
├── requirements.txt
├── .env.example                  # 环境变量示例
├── .github/workflows/deploy.yml  # GitHub Actions 自动部署
└── deploy/
    ├── ops-panel.service         # systemd 服务
    └── nginx-ssh-web.conf        # Nginx 站点配置示例
```

## 本地运行

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env
set -a; . ./.env; set +a
./venv/bin/python app.py
```

访问 `http://127.0.0.1:8002`。

## 环境变量

| 变量 | 说明 |
|---|---|
| `PANEL_SECRET_KEY` | Flask 会话签名密钥（随机长字符串） |
| `PANEL_FERNET_KEY` | 加密存储服务器密码/私钥的 Fernet 密钥（32 字节 urlsafe base64） |
| `PANEL_PUBLIC_URL` | 面板公网地址，如 `https://ssh-web.cc.cd` |
| `PANEL_DB_PATH` | SQLite 路径，默认 `./panel.db` |
| `GITHUB_CLIENT_ID` | GitHub OAuth App Client ID（可选） |
| `GITHUB_CLIENT_SECRET` | GitHub OAuth App Client Secret（可选） |
| `GITHUB_REDIRECT_URI` | 回调地址，默认 `${PANEL_PUBLIC_URL}/auth/github/callback` |

先生成密钥：

```bash
python3 - <<'PY'
import base64, os, secrets
print('PANEL_SECRET_KEY=' + secrets.token_hex(32))
print('PANEL_FERNET_KEY=' + base64.urlsafe_b64encode(os.urandom(32)).decode())
PY
```

## GitHub OAuth 登录

1. GitHub → Settings → Developer settings → OAuth Apps → New OAuth App
2. Homepage URL：`https://ssh-web.cc.cd`
3. Authorization callback URL：`https://ssh-web.cc.cd/auth/github/callback`
4. 将 Client ID / Secret 填入环境变量并重启服务，登录页会出现 GitHub 登录按钮

## 服务器部署

```bash
# 系统依赖
apt-get install -y python3-venv nginx certbot python3-certbot-nginx

# 代码和虚拟环境
mkdir -p /var/www/ops-panel
cp -r . /var/www/ops-panel/
cd /var/www/ops-panel
python3 -m venv venv
./venv/bin/pip install -r requirements.txt

# 环境变量
# 参考 .env.example 写入 /etc/ops-panel.env，权限 600
```

- systemd：把 `deploy/ops-panel.service` 复制到 `/etc/systemd/system/ops-panel.service`
- Nginx：把 `deploy/nginx-ssh-web.conf` 复制到 `/etc/nginx/sites-available/ssh-web` 并软链到 `sites-enabled`
- HTTPS：`certbot --nginx -d ssh-web.cc.cd`

## GitHub Actions 自动部署

仓库 `.github/workflows/deploy.yml` 会在 `push` 到 `main` 时自动：

1. 校验 `app.py` 语法
2. 通过 rsync 把代码同步到服务器的 `/var/www/ops-panel`
3. 安装依赖、校验、重启 `ops-panel` 服务

需要在仓库 **Settings → Secrets and variables → Actions** 中配置：

| Secret | 说明 |
|---|---|
| `SSH_HOST` | 服务器公网 IP 或域名 |
| `SSH_PORT` | 22 |
| `SSH_USER` | 部署用户（需有 root 或免密 sudo） |
| `SSH_PRIVATE_KEY` | 对应的 SSH 私钥（推荐专用 ed25519 key） |

工作流只在 `push` 到 `main` 时触发，不响应 fork 的 Pull Request，避免泄露 Secrets。

## 安全说明

- 服务器密码/私钥使用 Fernet（AES + HMAC）加密后存入 SQLite，接口不会返回明文
- SSH 首次连接自动信任主机指纹，请确认服务器地址正确；优先使用 SSH 密钥
- 非 root 用户需要免密 sudo 才能执行 Nginx、端口等管理操作
- 文件删除只允许 `/var/www`、`/srv`、`/tmp` 下；Nginx 配置编辑限制在 `/etc/nginx` 受控路径
- 注册入口默认公开，正式运营建议增加邮箱验证、验证码或邀请码
- 云服务器安全组端口无法通过 SSH 控制，需在云控制台单独放行
