const { app, BrowserWindow, Menu, shell } = require('electron');
const path = require('path');

const PANEL_URL = 'https://ssh-web.cc.cd/';
const APP_NAME = '大肥鱼ssh';

app.setName(APP_NAME);
if (process.platform === 'win32') {
  app.setAppUserModelId('com.dafeiyussh.opspanel');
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
  win.loadURL(PANEL_URL);

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://ssh-web.cc.cd') ||
        url.startsWith('https://github.com') ||
        url.startsWith('https://api.github.com')) {
      win.loadURL(url);
    } else {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });
}

app.whenReady().then(() => {
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
