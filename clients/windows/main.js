const { app, BrowserWindow, Menu, shell } = require('electron');
const path = require('path');

const PANEL_URL = 'https://ssh-web.cc.cd/';

function createWindow() {
  const win = new BrowserWindow({
    width: 1320,
    height: 880,
    minWidth: 940,
    minHeight: 620,
    title: '大肥鱼云运维',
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
