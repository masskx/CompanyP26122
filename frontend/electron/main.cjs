const { app, BrowserWindow, shell } = require('electron')
const path = require('node:path')
const { pathToFileURL } = require('node:url')

const DEV_SERVER_URL = 'http://127.0.0.1:5173'
const RENDERER_ENTRY = path.join(__dirname, '..', 'dist', 'index.html')

function isInternalURL(url) {
  if (!app.isPackaged) {
    return url.startsWith(DEV_SERVER_URL)
  }

  return url.startsWith(pathToFileURL(path.dirname(RENDERER_ENTRY)).href)
}

function openExternalURL(url) {
  if (url.startsWith('https://') || url.startsWith('http://')) {
    void shell.openExternal(url)
  }
}

function createWindow() {
  const window = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1280,
    minHeight: 720,
    show: false,
    autoHideMenuBar: true,
    backgroundColor: '#08315a',
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  })

  window.once('ready-to-show', () => {
    window.show()
  })

  window.webContents.setWindowOpenHandler(({ url }) => {
    openExternalURL(url)
    return { action: 'deny' }
  })

  window.webContents.on('will-navigate', (event, url) => {
    if (isInternalURL(url)) {
      return
    }

    event.preventDefault()
    openExternalURL(url)
  })

  if (app.isPackaged) {
    void window.loadFile(RENDERER_ENTRY)
  } else {
    void window.loadURL(DEV_SERVER_URL)
  }
}

app.whenReady().then(() => {
  createWindow()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow()
    }
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit()
  }
})
