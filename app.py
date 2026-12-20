import base64
import hashlib
import io
import json
import os
import posixpath
import re
import secrets
import shlex
import socket
import sqlite3
import stat
import time
import urllib.parse
import urllib.request
from datetime import timedelta
from functools import wraps

import paramiko
from cryptography.fernet import Fernet, InvalidToken
from flask import Flask, jsonify, request, send_from_directory, session, redirect
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_MODE = (os.environ.get('PANEL_LOCAL_MODE') or '').strip().lower() in ('1', 'true', 'yes', 'on')
LOCAL_USER_ID = int(os.environ.get('PANEL_LOCAL_USER_ID') or '1')
LOCAL_DATA_DIR = ''
if LOCAL_MODE:
    LOCAL_DATA_DIR = os.environ.get('PANEL_DATA_DIR') or os.path.join(BASE_DIR, 'local-data')
    os.makedirs(LOCAL_DATA_DIR, exist_ok=True)
    DB_PATH = os.environ.get('PANEL_DB_PATH') or os.path.join(LOCAL_DATA_DIR, 'panel.db')
    key_path = os.path.join(LOCAL_DATA_DIR, 'local-keys.json')
    keys = {}
    try:
        with open(key_path, 'r', encoding='utf-8') as f:
            keys = json.load(f) or {}
    except (OSError, ValueError):
        keys = {}
    SECRET_KEY = os.environ.get('PANEL_SECRET_KEY') or keys.get('secret_key') or secrets.token_hex(32)
    FERNET_KEY = os.environ.get('PANEL_FERNET_KEY') or keys.get('fernet_key') or base64.urlsafe_b64encode(os.urandom(32)).decode()
    if keys.get('secret_key') != SECRET_KEY or keys.get('fernet_key') != FERNET_KEY:
        keys = {'secret_key': SECRET_KEY, 'fernet_key': FERNET_KEY}
        try:
            tmp_path = key_path + '.tmp'
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(keys, f)
            os.replace(tmp_path, key_path)
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
        except OSError:
            pass
    PUBLIC_URL = (os.environ.get('PANEL_PUBLIC_URL') or 'http://127.0.0.1').rstrip('/')
else:
    DB_PATH = os.environ.get('PANEL_DB_PATH', os.path.join(BASE_DIR, 'panel.db'))
    PUBLIC_URL = os.environ.get('PANEL_PUBLIC_URL', 'https://ssh-web.cc.cd').rstrip('/')
    SECRET_KEY = os.environ.get('PANEL_SECRET_KEY') or secrets.token_hex(32)
    FERNET_KEY = os.environ.get('PANEL_FERNET_KEY') or base64.urlsafe_b64encode(
        hashlib.sha256(SECRET_KEY.encode()).digest()).decode()
FERNET = Fernet(FERNET_KEY.encode() if isinstance(FERNET_KEY, str) else FERNET_KEY)

GITHUB_CLIENT_ID = (os.environ.get('GITHUB_CLIENT_ID') or '').strip()
GITHUB_CLIENT_SECRET = (os.environ.get('GITHUB_CLIENT_SECRET') or '').strip()
GITHUB_REDIRECT_URI = (os.environ.get('GITHUB_REDIRECT_URI') or (PUBLIC_URL + '/auth/github/callback')).strip()
if LOCAL_MODE:
    GITHUB_CLIENT_ID = ''
    GITHUB_CLIENT_SECRET = ''

app = Flask(__name__, static_folder='static')
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=PUBLIC_URL.startswith('https://'),
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
    MAX_CONTENT_LENGTH=64 * 1024 * 1024,
)

SERVER_NAME_RE = re.compile(r'^[a-zA-Z0-9_][a-zA-Z0-9._-]{0,80}$')
DOMAIN_RE = re.compile(r'^(?=.{1,253}$)([a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$')
PORT_RE = re.compile(r'^[0-9]{1,5}$')
DELETE_ROOTS = ('/var/www/', '/srv/', '/tmp/')
PROTECTED_PATHS = {
    '/', '/etc', '/usr', '/bin', '/sbin', '/lib', '/lib64', '/boot', '/dev', '/proc',
    '/sys', '/run', '/var', '/var/www', '/home', '/root', '/opt', '/srv', '/tmp',
}


class RemoteError(Exception):
    pass


# ---------------- database ----------------

def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = db()
    conn.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE,
        password TEXT,
        github_id INTEGER UNIQUE,
        github_login TEXT,
        display_name TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS servers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        host TEXT NOT NULL,
        port INTEGER NOT NULL DEFAULT 22,
        username TEXT NOT NULL,
        auth_type TEXT NOT NULL DEFAULT 'password',
        secret_enc TEXT NOT NULL,
        passphrase_enc TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)''')
    if LOCAL_MODE:
        conn.execute(
            'INSERT OR IGNORE INTO users (id, email, password, display_name) VALUES (?,?,?,?)',
            (LOCAL_USER_ID, 'local@localhost', '', '本地用户'))
    conn.commit()
    conn.close()


init_db()


def encrypt(text):
    return FERNET.encrypt(text.encode('utf-8')).decode('ascii')


def decrypt(token):
    try:
        return FERNET.decrypt(token.encode('ascii')).decode('utf-8')
    except InvalidToken:
        raise RemoteError('凭据解密失败，请重新添加服务器')


# ---------------- auth helpers ----------------

def current_user():
    if LOCAL_MODE:
        conn = db()
        row = conn.execute('SELECT * FROM users WHERE id=?', (LOCAL_USER_ID,)).fetchone()
        conn.close()
        return row
    uid = session.get('uid')
    if not uid:
        return None
    conn = db()
    row = conn.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    conn.close()
    return row


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user():
            return jsonify({'success': False, 'message': '请先登录'}), 401
        return fn(*args, **kwargs)
    return wrapper


def github_enabled():
    return bool(GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET) and not LOCAL_MODE


@app.route('/')
def index():
    return send_from_directory('static', 'index.html')


@app.route('/api/me')
def api_me():
    user = current_user()
    if not user:
        return jsonify({'logged_in': False, 'github_enabled': github_enabled(), 'local_mode': LOCAL_MODE})
    return jsonify({
        'logged_in': True,
        'id': user['id'],
        'email': user['email'],
        'name': user['display_name'] or user['github_login'] or (user['email'] or '').split('@')[0],
        'github_login': user['github_login'] or '',
        'github_enabled': github_enabled(),
        'local_mode': LOCAL_MODE,
    })


@app.route('/api/register', methods=['POST'])
def api_register():
    if LOCAL_MODE:
        return jsonify({'success': False, 'message': '本地版不使用注册流程'}), 404
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        return jsonify({'success': False, 'message': '邮箱格式不正确'}), 400
    if len(password) < 8:
        return jsonify({'success': False, 'message': '密码至少 8 位'}), 400
    if len(password) > 128:
        return jsonify({'success': False, 'message': '密码太长'}), 400
    conn = db()
    try:
        cur = conn.execute(
            'INSERT INTO users (email, password, display_name) VALUES (?,?,?)',
            (email, generate_password_hash(password), email.split('@')[0]))
        conn.commit()
        uid = cur.lastrowid
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({'success': False, 'message': '该邮箱已注册'}), 400
    conn.close()
    session.clear()
    session['uid'] = uid
    session.permanent = True
    return jsonify({'success': True, 'email': email})


@app.route('/api/login', methods=['POST'])
def api_login():
    if LOCAL_MODE:
        return jsonify({'success': False, 'message': '本地版不使用登录流程'}), 404
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    if not email or not password:
        return jsonify({'success': False, 'message': '请输入邮箱和密码'}), 400
    conn = db()
    row = conn.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
    conn.close()
    if not row or not row['password'] or not check_password_hash(row['password'], password):
        return jsonify({'success': False, 'message': '邮箱或密码错误'}), 401
    session.clear()
    session['uid'] = row['id']
    session.permanent = True
    return jsonify({'success': True, 'email': row['email']})


@app.route('/api/logout', methods=['POST'])
def api_logout():
    if LOCAL_MODE:
        return jsonify({'success': False, 'message': '本地版不使用登录流程'}), 404
    session.clear()
    return jsonify({'success': True})


# ---------------- GitHub OAuth ----------------

@app.route('/auth/github')
def auth_github():
    if LOCAL_MODE:
        return 'Not Found', 404
    if not github_enabled():
        return redirect('/?oauth_error=github_not_configured')
    state = secrets.token_urlsafe(24)
    session['oauth_state'] = state
    params = urllib.parse.urlencode({
        'client_id': GITHUB_CLIENT_ID,
        'redirect_uri': GITHUB_REDIRECT_URI,
        'scope': 'read:user user:email',
        'state': state,
    })
    return redirect('https://github.com/login/oauth/authorize?' + params)


@app.route('/auth/github/callback')
def auth_github_callback():
    if LOCAL_MODE:
        return 'Not Found', 404
    if not github_enabled():
        return redirect('/?oauth_error=github_not_configured')
    error = request.args.get('error')
    state = request.args.get('state')
    code = request.args.get('code')
    expected = session.pop('oauth_state', None)
    if error:
        return redirect('/?oauth_error=github_denied')
    if not state or not expected or state != expected or not code:
        return redirect('/?oauth_error=github_state')

    try:
        data = urllib.parse.urlencode({
            'client_id': GITHUB_CLIENT_ID,
            'client_secret': GITHUB_CLIENT_SECRET,
            'code': code,
            'redirect_uri': GITHUB_REDIRECT_URI,
        }).encode()
        req = urllib.request.Request(
            'https://github.com/login/oauth/access_token', data=data,
            headers={'Accept': 'application/json', 'User-Agent': 'ops-panel'})
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode())
        token = payload.get('access_token')
        if not token:
            raise RuntimeError('no token')
        req = urllib.request.Request(
            'https://api.github.com/user',
            headers={'Authorization': 'Bearer ' + token,
                     'Accept': 'application/vnd.github+json',
                     'User-Agent': 'ops-panel'})
        with urllib.request.urlopen(req, timeout=20) as resp:
            gh = json.loads(resp.read().decode())
    except Exception:
        return redirect('/?oauth_error=github_failed')

    gh_id = int(gh.get('id'))
    gh_login = gh.get('login') or ('github%d' % gh_id)
    gh_name = gh.get('name') or gh_login
    gh_email = (gh.get('email') or '').strip().lower()

    conn = db()
    row = conn.execute('SELECT * FROM users WHERE github_id=?', (gh_id,)).fetchone()
    if not row:
        if not gh_email:
            gh_email = '%s@users.noreply.github.com' % gh_login
        existing = conn.execute('SELECT id FROM users WHERE email=?', (gh_email,)).fetchone()
        if existing:
            gh_email = 'github-%d@users.noreply.github.com' % gh_id
        cur = conn.execute(
            'INSERT INTO users (email, password, github_id, github_login, display_name) VALUES (?,?,?,?,?)',
            (gh_email, None, gh_id, gh_login, gh_name))
        conn.commit()
        uid = cur.lastrowid
    else:
        uid = row['id']
        conn.execute('UPDATE users SET github_login=?, display_name=? WHERE id=?',
                     (gh_login, gh_name, uid))
        conn.commit()
    conn.close()

    session.clear()
    session['uid'] = uid
    session.permanent = True
    return redirect('/')


# ---------------- SSH / remote helpers ----------------

class Remote:
    def __init__(self, server):
        self.server = server
        self.client = None
        self._sftp = None
        self._is_root = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    def connect(self):
        host = self.server['host']
        port = int(self.server['port'])
        username = self.server['username']
        kwargs = dict(
            hostname=host, port=port, username=username,
            timeout=15, banner_timeout=15, auth_timeout=15,
            look_for_keys=False, allow_agent=False)
        if self.server['auth_type'] == 'key':
            pem = decrypt(self.server['secret_enc'])
            passphrase = decrypt(self.server['passphrase_enc']) if self.server['passphrase_enc'] else None
            kwargs['pkey'] = load_private_key(pem, passphrase)
        else:
            kwargs['password'] = decrypt(self.server['secret_enc'])
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(**kwargs)
        self.client = client
        return self

    def close(self):
        if self._sftp is not None:
            try:
                self._sftp.close()
            except Exception:
                pass
            self._sftp = None
        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None

    def sftp(self):
        if self._sftp is None:
            self._sftp = self.client.open_sftp()
        return self._sftp

    def is_root(self):
        if self._is_root is None:
            out, _ = self.run('id -u')
            self._is_root = out.strip() == '0'
        return self._is_root

    def run(self, cmd, sudo=False, timeout=60):
        if sudo and not self.is_root():
            cmd = 'sudo -n ' + cmd
        stdin, stdout, stderr = self.client.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode('utf-8', 'replace')
        err = stderr.read().decode('utf-8', 'replace')
        code = stdout.channel.recv_exit_status()
        if code != 0:
            message = (err or out or ('exit code %d' % code)).strip()
            if 'a password is required' in message or 'no tty present' in message:
                message = '远程用户不是 root，且没有免密 sudo 权限，无法执行管理操作'
            raise RemoteError(message[-2000:])
        return out, err

    def read_bytes(self, path):
        try:
            with self.sftp().open(path, 'rb') as f:
                return f.read()
        except IOError:
            if self.is_root():
                raise
            out, _ = self.run('sudo -n cat -- ' + shlex.quote(path))
            return out.encode('utf-8')

    def write_bytes(self, path, data):
        try:
            with self.sftp().open(path, 'wb') as f:
                f.write(data)
            return
        except IOError:
            if self.is_root():
                raise
            b64 = base64.b64encode(data).decode('ascii')
            self.run("echo %s | base64 -d | sudo -n tee -- %s >/dev/null"
                     % (shlex.quote(b64), shlex.quote(path)))

    def write_text(self, path, text):
        self.write_bytes(path, text.encode('utf-8'))


def load_private_key(pem, passphrase):
    candidates = [getattr(paramiko, n, None) for n in ('Ed25519Key', 'RSAKey', 'ECDSAKey')]
    last = None
    for cls in candidates:
        if cls is None:
            continue
        try:
            return cls.from_private_key(io.StringIO(pem.strip() + '\n'), password=passphrase)
        except Exception as e:
            last = e
    raise RemoteError('无法解析私钥：%s' % (last or '格式不支持'))


def clean_remote_path(raw, default=None):
    raw = raw if raw is not None else default
    if not raw:
        return None
    raw = str(raw)
    if '\x00' in raw or '\n' in raw or '\r' in raw:
        return None
    if not raw.startswith('/'):
        return None
    return posixpath.normpath(raw)


def valid_nginx_path(path):
    if path == '/etc/nginx/nginx.conf':
        return True
    if re.fullmatch(r'/etc/nginx/conf\.d/[A-Za-z0-9._-]+\.conf', path):
        return True
    if re.fullmatch(r'/etc/nginx/sites-available/[A-Za-z0-9._-]+', path):
        return True
    return False


def valid_root_path(path):
    if not path or not path.startswith('/var/www/'):
        return False
    if path == '/var/www/':
        return False
    return bool(re.fullmatch(r'/var/www/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*', path))


def sftp_list(remote, path):
    try:
        return remote.sftp().listdir_attr(path)
    except IOError:
        if remote.is_root():
            raise
        out, _ = remote.run('sudo -n find -- %s -maxdepth 1 -mindepth 1 -printf "%%f\\n" 2>/dev/null'
                            % shlex.quote(path))
        names = [n for n in out.splitlines() if n]
        entries = []
        for name in names:
            try:
                a = remote.sftp().lstat(posixpath.join(path, name))
                entries.append(a)
            except Exception:
                continue
        return entries


def server_route(fn):
    @wraps(fn)
    @login_required
    def wrapper(sid, *args, **kwargs):
        user = current_user()
        conn = db()
        row = conn.execute('SELECT * FROM servers WHERE id=? AND user_id=?', (sid, user['id'])).fetchone()
        conn.close()
        if not row:
            return jsonify({'success': False, 'message': '服务器不存在'}), 404
        try:
            return fn(row, *args, **kwargs)
        except paramiko.AuthenticationException:
            return jsonify({'success': False, 'message': 'SSH 认证失败，请检查用户名、密码或私钥'}), 401
        except (socket.timeout, TimeoutError):
            return jsonify({'success': False, 'message': 'SSH 连接超时'}), 504
        except paramiko.SSHException as e:
            return jsonify({'success': False, 'message': 'SSH 错误：%s' % e}), 502
        except RemoteError as e:
            return jsonify({'success': False, 'message': str(e)}), 502
        except (IOError, OSError) as e:
            return jsonify({'success': False, 'message': '远程操作失败：%s' % e}), 502
    return wrapper


def connect_test(creds):
    with Remote(creds) as remote:
        remote.is_root()
        return True


def parse_ssh_error(exc):
    if isinstance(exc, paramiko.AuthenticationException):
        return 'SSH 认证失败，请检查用户名、密码/私钥'
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return '连接超时，请检查主机、端口和网络'
    if isinstance(exc, RemoteError):
        return str(exc)
    return '连接失败：%s' % exc


# ---------------- server management ----------------

def mask_server(row):
    return {
        'id': row['id'],
        'name': row['name'],
        'host': row['host'],
        'port': row['port'],
        'username': row['username'],
        'auth_type': row['auth_type'],
        'created_at': row['created_at'],
    }


@app.route('/api/servers', methods=['GET'])
@login_required
def servers_list():
    conn = db()
    rows = conn.execute('SELECT * FROM servers WHERE user_id=? ORDER BY id DESC',
                        (current_user()['id'],)).fetchall()
    conn.close()
    return jsonify({'success': True, 'servers': [mask_server(r) for r in rows]})


@app.route('/api/servers', methods=['POST'])
@login_required
def server_add():
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()[:60]
    host = (data.get('host') or '').strip()
    username = (data.get('username') or '').strip()
    auth_type = data.get('auth_type') or 'password'
    port = str(data.get('port') or '22').strip()
    if not name or not host or not username:
        return jsonify({'success': False, 'message': '名称、主机、用户名都不能为空'}), 400
    if not PORT_RE.fullmatch(port) or not (1 <= int(port) <= 65535):
        return jsonify({'success': False, 'message': 'SSH 端口不正确'}), 400
    if auth_type not in ('password', 'key'):
        return jsonify({'success': False, 'message': '认证方式不正确'}), 400
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', username):
        return jsonify({'success': False, 'message': '用户名格式不正确'}), 400
    if not re.fullmatch(r'[A-Za-z0-9._:-]{1,255}', host):
        host = ''
    if not host:
        return jsonify({'success': False, 'message': '主机地址格式不正确'}), 400

    if auth_type == 'password':
        secret = data.get('password') or ''
        if not secret:
            return jsonify({'success': False, 'message': '请填写 SSH 密码'}), 400
        passphrase = None
    else:
        secret = data.get('private_key') or ''
        if '-----BEGIN' not in secret:
            return jsonify({'success': False, 'message': '请粘贴完整的 SSH 私钥'}), 400
        passphrase = data.get('passphrase') or None

    creds = {
        'host': host, 'port': int(port), 'username': username,
        'auth_type': auth_type, 'secret_enc': encrypt(secret),
        'passphrase_enc': encrypt(passphrase) if passphrase else None,
    }
    try:
        connect_test(creds)
    except Exception as e:
        return jsonify({'success': False, 'message': parse_ssh_error(e)}), 400

    conn = db()
    cur = conn.execute(
        '''INSERT INTO servers (user_id, name, host, port, username, auth_type, secret_enc, passphrase_enc)
           VALUES (?,?,?,?,?,?,?,?)''',
        (current_user()['id'], name, host, int(port), username, auth_type,
         creds['secret_enc'], creds['passphrase_enc']))
    conn.commit()
    sid = cur.lastrowid
    row = conn.execute('SELECT * FROM servers WHERE id=?', (sid,)).fetchone()
    conn.close()
    return jsonify({'success': True, 'server': mask_server(row)})


@app.route('/api/servers/<int:sid>', methods=['DELETE'])
@server_route
def server_delete(server):
    conn = db()
    conn.execute('DELETE FROM servers WHERE id=?', (server['id'],))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/api/servers/<int:sid>/overview')
@server_route
def server_overview(server):
    with Remote(server) as remote:
        root = remote.is_root()
        out, _ = remote.run(
            "hostname; echo __SEP__; grep '^PRETTY_NAME=' /etc/os-release 2>/dev/null; "
            "echo __SEP__; nginx -v 2>&1; echo __SEP__; systemctl is-active nginx 2>&1; "
            "echo __SEP__; uptime -p 2>&1; echo __SEP__; df -h / | tail -1")
    parts = [p.strip() for p in out.split('__SEP__')]
    while len(parts) < 6:
        parts.append('')
    return jsonify({'success': True, 'overview': {
        'hostname': parts[0],
        'os': parts[1].replace('PRETTY_NAME=', '').strip('"'),
        'nginx_version': parts[2],
        'nginx_active': parts[3],
        'uptime': parts[4],
        'disk': parts[5],
        'is_root': root,
    }})


# ---------------- Nginx ----------------

@app.route('/api/servers/<int:sid>/nginx')
@server_route
def nginx_info(server):
    with Remote(server) as remote:
        out, _ = remote.run(
            "for d in sites-available sites-enabled conf.d; do echo \"[$d]\"; "
            "ls -1 /etc/nginx/$d 2>/dev/null; done; true")
        try:
            version, _ = remote.run("nginx -v 2>&1")
        except RemoteError:
            version = ''
        try:
            active, _ = remote.run("systemctl is-active nginx 2>&1")
        except RemoteError:
            active = 'unknown'
    sections = {}
    cur = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            cur = line[1:-1]
            sections[cur] = []
        elif line and cur:
            sections[cur].append(line)
    sites = []
    for name in sorted(sections.get('sites-available', [])):
        sites.append({'name': name, 'enabled': name in sections.get('sites-enabled', [])})
    files = [{'path': '/etc/nginx/nginx.conf', 'name': 'nginx.conf', 'kind': 'main'}]
    for name in sorted(sections.get('conf.d', [])):
        if name.endswith('.conf'):
            files.append({'path': '/etc/nginx/conf.d/' + name, 'name': name, 'kind': 'conf.d'})
    for name in sorted(sections.get('sites-available', [])):
        if '.' in name and name.endswith('.bak'):
            continue
        files.append({'path': '/etc/nginx/sites-available/' + name, 'name': name, 'kind': 'sites-available'})
    return jsonify({'success': True, 'nginx': {
        'version': version.strip(), 'active': active.strip(),
        'files': files, 'sites': sites,
    }})


@app.route('/api/servers/<int:sid>/nginx/config')
@server_route
def nginx_config_get(server):
    path = clean_remote_path(request.args.get('path'))
    if not path or not valid_nginx_path(path):
        return jsonify({'success': False, 'message': '配置文件路径不合法'}), 400
    with Remote(server) as remote:
        data = remote.read_bytes(path)
    if len(data) > 2 * 1024 * 1024:
        return jsonify({'success': False, 'message': '配置文件过大'}), 400
    return jsonify({'success': True, 'path': path, 'content': data.decode('utf-8', 'replace')})


@app.route('/api/servers/<int:sid>/nginx/config', methods=['POST'])
@server_route
def nginx_config_save(server):
    data = request.get_json(silent=True) or {}
    path = clean_remote_path(data.get('path'))
    if not path or not valid_nginx_path(path):
        return jsonify({'success': False, 'message': '配置文件路径不合法'}), 400
    content = data.get('content')
    if not isinstance(content, str) or len(content.encode('utf-8')) > 2 * 1024 * 1024:
        return jsonify({'success': False, 'message': '内容不合法或过大'}), 400
    backup = '/tmp/ops-panel-nginx-%s.bak' % secrets.token_hex(6)
    with Remote(server) as remote:
        try:
            remote.run('cp -a -- %s %s' % (shlex.quote(path), shlex.quote(backup)), sudo=True)
        except RemoteError:
            return jsonify({'success': False, 'message': '无法备份原配置，请确认用户有权限'}), 400
        try:
            remote.write_text(path, content)
            remote.run('nginx -t', sudo=True)
        except RemoteError as e:
            try:
                remote.run('cp -a -- %s %s' % (shlex.quote(backup), shlex.quote(path)), sudo=True)
            except Exception:
                pass
            try:
                remote.run('rm -f -- ' + shlex.quote(backup), sudo=True)
            except Exception:
                pass
            return jsonify({'success': False, 'message': 'Nginx 配置校验失败，已恢复原配置：%s' % e}), 400
        try:
            remote.run('systemctl reload nginx', sudo=True)
        finally:
            try:
                remote.run('rm -f -- ' + shlex.quote(backup), sudo=True)
            except Exception:
                pass
    return jsonify({'success': True, 'message': '配置已保存并通过校验，Nginx 已重载'})


@app.route('/api/servers/<int:sid>/nginx/config/new', methods=['POST'])
@server_route
def nginx_config_create(server):
    data = request.get_json(silent=True) or {}
    kind = (data.get('kind') or 'sites-available').strip()
    name = (data.get('name') or '').strip()
    content = data.get('content')
    enable = bool(data.get('enable', True))
    if kind not in ('sites-available', 'conf.d'):
        return jsonify({'success': False, 'message': '配置类型不正确'}), 400
    if not isinstance(content, str) or len(content.encode('utf-8')) > 2 * 1024 * 1024:
        return jsonify({'success': False, 'message': '内容不合法或过大'}), 400

    if kind == 'sites-available':
        if not SERVER_NAME_RE.fullmatch(name):
            return jsonify({'success': False, 'message': '站点配置文件名不合法'}), 400
        path = '/etc/nginx/sites-available/' + name
        enabled_path = '/etc/nginx/sites-enabled/' + name
    else:
        if not name.endswith('.conf'):
            name += '.conf'
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*\.conf', name):
            return jsonify({'success': False, 'message': '配置文件名不合法'}), 400
        path = '/etc/nginx/conf.d/' + name
        enabled_path = None

    if not valid_nginx_path(path):
        return jsonify({'success': False, 'message': '配置文件路径不合法'}), 400

    with Remote(server) as remote:
        try:
            remote.run('test -e ' + shlex.quote(path), sudo=True)
            return jsonify({'success': False, 'message': '配置文件已存在，请直接编辑或换个名字'}), 409
        except RemoteError:
            pass
        if enabled_path:
            try:
                remote.run('test -e ' + shlex.quote(enabled_path), sudo=True)
                return jsonify({'success': False, 'message': 'sites-enabled 中已存在同名站点，请先处理'}), 409
            except RemoteError:
                pass

        try:
            remote.write_text(path, content)
            if enabled_path:
                # 无论是否启用，都先临时链接以让 nginx -t 校验
                remote.run('ln -sfn -- %s %s' % (shlex.quote(path), shlex.quote(enabled_path)), sudo=True)
            remote.run('nginx -t', sudo=True)
            if enabled_path and not enable:
                remote.run('rm -f -- ' + shlex.quote(enabled_path), sudo=True)
                message = '配置已创建并通过校验（未启用站点）'
            else:
                remote.run('systemctl reload nginx', sudo=True)
                message = ('配置已创建并生效（conf.d）' if kind == 'conf.d'
                           else '配置已创建并启用，Nginx 已重载')
        except RemoteError as e:
            try:
                if enabled_path:
                    remote.run('rm -f -- ' + shlex.quote(enabled_path), sudo=True)
                remote.run('rm -f -- ' + shlex.quote(path), sudo=True)
            except Exception:
                pass
            return jsonify({'success': False, 'message': '创建失败，Nginx 校验未通过，已清理：%s' % e}), 400

    return jsonify({
        'success': True, 'message': message, 'path': path, 'name': name, 'kind': kind,
        'enabled': True if kind == 'conf.d' else enable,
    })


@app.route('/api/servers/<int:sid>/nginx/reload', methods=['POST'])
@server_route
def nginx_reload(server):
    with Remote(server) as remote:
        test_out, _ = remote.run('nginx -t', sudo=True)
        remote.run('systemctl reload nginx', sudo=True)
    return jsonify({'success': True, 'message': 'Nginx 配置校验通过并已重载', 'output': test_out.strip()})


@app.route('/api/servers/<int:sid>/nginx/site', methods=['POST'])
@server_route
def nginx_site_toggle(server):
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    enabled = bool(data.get('enabled'))
    if not SERVER_NAME_RE.fullmatch(name):
        return jsonify({'success': False, 'message': '站点名不合法'}), 400
    avail = '/etc/nginx/sites-available/' + name
    target = '/etc/nginx/sites-enabled/' + name
    with Remote(server) as remote:
        if enabled:
            try:
                remote.run('test -f ' + shlex.quote(avail), sudo=True)
            except RemoteError:
                return jsonify({'success': False, 'message': '站点配置文件不存在'}), 404
            remote.run('ln -sfn -- %s %s' % (shlex.quote(avail), shlex.quote(target)), sudo=True)
        else:
            remote.run('rm -f -- ' + shlex.quote(target), sudo=True)
        try:
            remote.run('nginx -t', sudo=True)
        except RemoteError as e:
            # roll back the symlink state
            try:
                if enabled:
                    remote.run('rm -f -- ' + shlex.quote(target), sudo=True)
                else:
                    remote.run('ln -sfn -- %s %s' % (shlex.quote(avail), shlex.quote(target)), sudo=True)
            except Exception:
                pass
            return jsonify({'success': False, 'message': '操作失败，已回滚：%s' % e}), 400
        remote.run('systemctl reload nginx', sudo=True)
    return jsonify({'success': True, 'message': '站点已' + ('启用' if enabled else '停用')})


# ---------------- files ----------------

@app.route('/api/servers/<int:sid>/files')
@server_route
def files_list(server):
    path = clean_remote_path(request.args.get('path'), '/var/www')
    if not path:
        return jsonify({'success': False, 'message': '路径不合法'}), 400
    with Remote(server) as remote:
        attrs = sftp_list(remote, path)
        entries = []
        for a in attrs[:2000]:
            full = posixpath.join(path, a.filename)
            mode = a.st_mode or 0
            is_dir = stat.S_ISDIR(mode)
            is_link = stat.S_ISLNK(mode)
            entries.append({
                'name': a.filename, 'path': full, 'is_dir': is_dir, 'is_link': is_link,
                'size': a.st_size or 0, 'mtime': a.st_mtime or 0,
                'perm': stat.filemode(mode),
            })
    entries.sort(key=lambda e: (not e['is_dir'], e['name'].lower()))
    parent = posixpath.dirname(path)
    return jsonify({'success': True, 'path': path, 'parent': parent, 'entries': entries})


@app.route('/api/servers/<int:sid>/file')
@server_route
def file_get(server):
    path = clean_remote_path(request.args.get('path'))
    if not path:
        return jsonify({'success': False, 'message': '路径不合法'}), 400
    if path.startswith('/etc/nginx/'):
        return jsonify({'success': False, 'message': 'Nginx 配置请在 Nginx 标签页修改'}), 400
    with Remote(server) as remote:
        data = remote.read_bytes(path)
    if len(data) > 1024 * 1024:
        return jsonify({'success': False, 'message': '文件超过 1MB，不支持在线编辑'}), 400
    if b'\x00' in data:
        return jsonify({'success': False, 'message': '二进制文件不支持预览'}), 400
    return jsonify({'success': True, 'path': path, 'content': data.decode('utf-8', 'replace')})


@app.route('/api/servers/<int:sid>/file', methods=['POST'])
@server_route
def file_save(server):
    data = request.get_json(silent=True) or {}
    path = clean_remote_path(data.get('path'))
    content = data.get('content')
    if not path or not isinstance(content, str):
        return jsonify({'success': False, 'message': '参数不正确'}), 400
    if path.startswith('/etc/nginx/'):
        return jsonify({'success': False, 'message': 'Nginx 配置请在 Nginx 标签页修改'}), 400
    if len(content.encode('utf-8')) > 2 * 1024 * 1024:
        return jsonify({'success': False, 'message': '内容过大'}), 400
    with Remote(server) as remote:
        remote.write_text(path, content)
    return jsonify({'success': True, 'message': '已保存'})


@app.route('/api/servers/<int:sid>/mkdir', methods=['POST'])
@server_route
def dir_make(server):
    data = request.get_json(silent=True) or {}
    path = clean_remote_path(data.get('path'))
    if not path:
        return jsonify({'success': False, 'message': '路径不合法'}), 400
    with Remote(server) as remote:
        try:
            remote.sftp().mkdir(path)
        except IOError:
            remote.run('mkdir -p -- ' + shlex.quote(path), sudo=True)
    return jsonify({'success': True, 'message': '目录已创建'})


@app.route('/api/servers/<int:sid>/file', methods=['DELETE'])
@server_route
def file_delete(server):
    data = request.get_json(silent=True) or {}
    path = clean_remote_path(data.get('path'))
    if not path or path in PROTECTED_PATHS:
        return jsonify({'success': False, 'message': '路径不合法'}), 400
    if not any(path.startswith(root) for root in DELETE_ROOTS):
        return jsonify({'success': False, 'message': '只允许删除 /var/www、/srv、/tmp 下的文件'}), 400
    with Remote(server) as remote:
        remote.run('rm -rf -- ' + shlex.quote(path), sudo=True)
    return jsonify({'success': True, 'message': '已删除'})


@app.route('/api/servers/<int:sid>/upload', methods=['POST'])
@server_route
def file_upload(server):
    f = request.files.get('file')
    directory = clean_remote_path(request.form.get('dir'), '/var/www')
    if not f or not directory:
        return jsonify({'success': False, 'message': '缺少文件或目录'}), 400
    filename = os.path.basename(f.filename or '')
    if not filename or filename in ('.', '..') or '/' in filename or '\\' in filename:
        return jsonify({'success': False, 'message': '文件名不合法'}), 400
    target = posixpath.join(directory, filename)
    with Remote(server) as remote:
        remote.sftp().putfo(f.stream, target)
    return jsonify({'success': True, 'message': '上传成功', 'path': target})


# ---------------- site initialization ----------------

@app.route('/api/servers/<int:sid>/init', methods=['POST'])
@server_route
def site_init(server):
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    domain = (data.get('domain') or '').strip().lower()
    root = clean_remote_path(data.get('root')) or ('/var/www/' + name)
    create_nginx = data.get('create_nginx', True)
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{1,30}', name):
        return jsonify({'success': False, 'message': '站点名只能用小写字母、数字、下划线、短横线，2-31 位'}), 400
    if not DOMAIN_RE.fullmatch(domain):
        return jsonify({'success': False, 'message': '域名格式不正确'}), 400
    if not valid_root_path(root):
        return jsonify({'success': False, 'message': '目录只能是 /var/www/ 下的路径'}), 400
    if not create_nginx and not valid_root_path(root):
        return jsonify({'success': False, 'message': '目录不合法'}), 400

    available = '/etc/nginx/sites-available/' + name
    enabled = '/etc/nginx/sites-enabled/' + name
    config_text = (
        'server {\n'
        '    listen 80;\n'
        '    listen [::]:80;\n'
        '    server_name %s;\n\n'
        '    root %s;\n'
        '    index index.html index.htm;\n\n'
        '    location / {\n'
        '        try_files $uri $uri/ =404;\n'
        '    }\n'
        '}\n' % (domain, root)
    )
    index_html = (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '<title>%s</title>\n</head>\n<body>\n'
        '<h1>%s</h1>\n<p>站点已由运维面板自动初始化。</p>\n</body>\n</html>\n'
        % (name, domain)
    )

    with Remote(server) as remote:
        if create_nginx:
            try:
                remote.run('test -e ' + shlex.quote(available))
                return jsonify({'success': False, 'message': '同名 Nginx 配置文件已存在，请换一个站点名'}), 409
            except RemoteError:
                pass
        root_existed = True
        try:
            remote.sftp().stat(root)
        except IOError:
            root_existed = False

        remote.run('mkdir -p -- ' + shlex.quote(root), sudo=True)
        remote.run('chmod 755 -- ' + shlex.quote(root), sudo=True)
        try:
            remote.run('chown -R www-data:www-data -- ' + shlex.quote(root), sudo=True)
        except RemoteError:
            pass

        index_path = posixpath.join(root, 'index.html')
        index_exists = False
        try:
            remote.sftp().stat(index_path)
            index_exists = True
        except IOError:
            pass
        if not index_exists:
            remote.write_text(index_path, index_html)

        if create_nginx:
            remote.write_text(available, config_text)
            remote.run('ln -sfn -- %s %s' % (shlex.quote(available), shlex.quote(enabled)), sudo=True)
            try:
                remote.run('nginx -t', sudo=True)
            except RemoteError as e:
                try:
                    remote.run('rm -f -- ' + shlex.quote(enabled), sudo=True)
                    remote.run('rm -f -- ' + shlex.quote(available), sudo=True)
                    if not root_existed:
                        remote.run('rm -rf -- ' + shlex.quote(root), sudo=True)
                except Exception:
                    pass
                return jsonify({'success': False, 'message': 'Nginx 配置校验失败，已回滚：%s' % e}), 400
            remote.run('systemctl reload nginx', sudo=True)
    return jsonify({'success': True, 'message': '目录初始化完成' + ('，Nginx 站点已启用' if create_nginx else ''),
                    'root': root, 'config': available if create_nginx else ''})


# ---------------- ports ----------------

def detect_firewalls(remote):
    out, _ = remote.run("command -v ufw >/dev/null 2>&1 && echo ufw; "
                        "command -v firewall-cmd >/dev/null 2>&1 && echo firewalld; true")
    tools = [x.strip() for x in out.splitlines() if x.strip()]
    return tools


@app.route('/api/servers/<int:sid>/ports')
@server_route
def ports_info(server):
    with Remote(server) as remote:
        tools = detect_firewalls(remote)
        output = ''
        if 'ufw' in tools:
            try:
                output, _ = remote.run('env LC_ALL=C ufw status numbered', sudo=True)
            except RemoteError as e:
                output = str(e)
        elif 'firewalld' in tools:
            try:
                output, _ = remote.run('firewall-cmd --list-all', sudo=True)
            except RemoteError as e:
                output = str(e)
        listening, _ = remote.run("ss -lnt 2>/dev/null | awk 'NR>1 {print $4}' | sort -u || true")
    return jsonify({'success': True, 'tools': tools, 'output': output.strip(),
                    'listening': listening.strip(),
                    'note': '云服务器（阿里云/腾讯云等）的安全组端口需要在控制台单独放行'})


@app.route('/api/servers/<int:sid>/ports/open', methods=['POST'])
@server_route
def port_open(server):
    data = request.get_json(silent=True) or {}
    proto = (data.get('protocol') or 'tcp').lower()
    port_raw = str(data.get('port') or '').strip()
    if proto not in ('tcp', 'udp'):
        return jsonify({'success': False, 'message': '协议只能是 tcp 或 udp'}), 400
    if not PORT_RE.fullmatch(port_raw) or not (1 <= int(port_raw) <= 65535):
        return jsonify({'success': False, 'message': '端口号不正确'}), 400
    port = int(port_raw)
    with Remote(server) as remote:
        tools = detect_firewalls(remote)
        if 'ufw' in tools:
            remote.run('ufw allow %d/%s' % (port, proto), sudo=True)
            out, _ = remote.run('env LC_ALL=C ufw status numbered', sudo=True)
            return jsonify({'success': True, 'message': 'ufw 已放行 %d/%s（云安全组仍需单独放行）' % (port, proto),
                            'output': out.strip()})
        if 'firewalld' in tools:
            remote.run('firewall-cmd --permanent --add-port=%d/%s' % (port, proto), sudo=True)
            out, _ = remote.run('firewall-cmd --reload', sudo=True)
            return jsonify({'success': True, 'message': 'firewalld 已放行 %d/%s' % (port, proto),
                            'output': out.strip()})
        return jsonify({'success': False, 'message': '未检测到 ufw 或 firewalld，请手动配置防火墙和云安全组'}), 400


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=8002)
