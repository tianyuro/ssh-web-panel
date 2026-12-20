const { app, BrowserWindow, Menu, shell, dialog } = require('electron');
const { spawn, spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const http = require('http');

const APP_NAME = '大肥鱼ssh';
let backendProcess = null;
let backendPort = null;
let mainWindow = null;

app.setName(APP_NAME);
if (process.platform === 'win32') {
  app.setAppUserModelId('com.dafeiyussh.opspanel');
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.exit(0);
}

function backendExecutable() {
  if (process.env.PANEL_BACKEND_EXE) return process.env.PANEL_BACKEND_EXE;
  const base = app.isPackaged ? process.resourcesPath : __dirname;
  return path.join(base, 'backend', 'backend.exe');
}

function makeDataDir() {
  const dir = path.join(app.getPath('userData'), 'local-data');
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function stopBackend() {
  const child = backendProcess;
  backendProcess = null;
  backendPort = null;
  if (!child || child.killed) return;
  try {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/pid', String(child.pid), '/f', '/t'], { windowsHide: true });
    } else {
      child.kill();
    }
  } catch (err) {
    // ignore shutdown errors
  }
}

function waitForHttp(port, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    function retry() {
      if (Date.now() > deadline) {
        reject(new Error('本地服务启动超时'));
        return;
      }
      setTimeout(tryOnce, 250);
    }
    function tryOnce() {
      const req = http.get({ host: '127.0.0.1', port, path: '/api/me', timeout: 1000 }, (res) => {
        res.resume();
        if (res.statusCode && res.statusCode < 500) {
          resolve();
        } else {
          retry();
        }
      });
      req.on('timeout', () => req.destroy(new Error('timeout')));
      req.on('error', retry);
    }
    tryOnce();
  });
}

function startBackend() {
  if (backendPort) return Promise.resolve(backendPort);
  return new Promise((resolve, reject) => {
    const exe = backendExecutable();
    if (!fs.existsSync(exe)) {
      reject(new Error('未找到本地后端程序：' + exe));
      return;
    }
    const dataDir = makeDataDir();
    const logFile = path.join(dataDir, 'backend.log');
    let stdoutBuf = '';
    let stderrTail = '';
    let done = false;
    let timer = null;

    function finishError(error) {
      if (done) return;
      done = true;
      if (timer) clearTimeout(timer);
      reject(error);
    }

    backendProcess = spawn(exe, [], {
      env: Object.assign({}, process.env, {
        PANEL_LOCAL_MODE: '1',
        PANEL_DATA_DIR: dataDir,
        PANEL_LOCAL_PORT: '0',
        PYTHONUNBUFFERED: '1',
        PYTHONUTF8: '1',
        PYTHONIOENCODING: 'utf-8'
      }),
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe']
    });

    timer = setTimeout(() => finishError(new Error('本地服务启动超时')), 30000);

    backendProcess.stdout.setEncoding('utf8');
    backendProcess.stdout.on('data', (chunk) => {
      stdoutBuf += chunk;
      let idx;
      while ((idx = stdoutBuf.indexOf('\n')) >= 0) {
        const line = stdoutBuf.slice(0, idx).trim();
        stdoutBuf = stdoutBuf.slice(idx + 1);
        if (/^\d+$/.test(line) && !done) {
          const port = Number(line);
          waitForHttp(port, 20000).then(() => {
            if (done) return;
            done = true;
            if (timer) clearTimeout(timer);
            backendPort = port;
            resolve(port);
          }).catch(finishError);
        }
      }
    });

    backendProcess.stderr.setEncoding('utf8');
    backendProcess.stderr.on('data', (chunk) => {
      stderrTail = (stderrTail + chunk).slice(-4000);
      try {
        fs.appendFileSync(logFile, chunk);
      } catch (err) {
        // ignore log errors
      }
    });

    backendProcess.on('error', finishError);
    backendProcess.on('exit', (code, signal) => {
      backendProcess = null;
      if (!done) {
        const detail = stderrTail ? '\n' + stderrTail.trim() : '';
        finishError(new Error('本地服务启动失败（' + (code == null ? signal : code) + '）' + detail));
      }
    });
  });
}

function splashHtml() {
  return '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + APP_NAME + '</title></head>' +
    '<body style="margin:0;background:#0b0d14;color:#e8ebf2;font-family:Microsoft YaHei,Arial,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh">' +
    '<div style="text-align:center"><div style="font-size:24px;font-weight:700">' + APP_NAME + '</div>' +
    '<div style="color:#8a91a6;margin-top:10px">正在启动本地服务…</div></div></body></html>';
}

function errorHtml(message) {
  const safe = String(message == null ? '' : message)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + APP_NAME + '</title></head>' +
    '<body style="margin:0;background:#0b0d14;color:#e8ebf2;font-family:Microsoft YaHei,Arial,sans-serif;padding:40px">' +
    '<h2>' + APP_NAME + ' 启动失败</h2>' +
    '<pre style="white-space:pre-wrap;color:#ffb020">' + safe + '</pre></body></html>';
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1320,
    height: 880,
    minWidth: 940,
    minHeight: 620,
    title: APP_NAME,
    icon: path.join(__dirname, 'build', 'icon.ico'),
    backgroundColor: '#0b0d14',
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      webSecurity: true,
      spellcheck: false
    }
  });

  Menu.setApplicationMenu(null);
  win.on('page-title-updated', (event) => {
    event.preventDefault();
    win.setTitle(APP_NAME);
  });
  win.once('ready-to-show', () => win.show());
  win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(splashHtml()));

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('http://127.0.0.1:') || url.startsWith('https://127.0.0.1:')) {
      win.loadURL(url);
    } else if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (event, url) => {
    if (url.startsWith('http://127.0.0.1:') || url.startsWith('https://127.0.0.1:') ||
        url.startsWith('data:') || url.startsWith('file:')) {
      return;
    }
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
  });

  const loadLocal = (port) => {
    if (!win.isDestroyed()) win.loadURL('http://127.0.0.1:' + port + '/?local=1');
  };
  if (backendPort) {
    loadLocal(backendPort);
  } else {
    startBackend().then(loadLocal).catch((err) => {
      if (win.isDestroyed()) return;
      win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(errorHtml(err.message)));
      dialog.showErrorBox(APP_NAME + ' 启动失败', err.message);
    });
  }

  return win;
}

app.on('second-instance', () => {
  if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  }
});

app.whenReady().then(() => {
  mainWindow = createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) mainWindow = createWindow();
  });
});

app.on('before-quit', stopBackend);

app.on('window-all-closed', () => {
  stopBackend();
  if (process.platform !== 'darwin') app.quit();
});
