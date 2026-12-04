import { defineConfig } from '@playwright/test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const isWin = process.platform === 'win32';
const venvPython = path.resolve(
  __dirname,
  '..',
  'backend',
  '.venv',
  isWin ? 'Scripts' : 'bin',
  isWin ? 'python.exe' : 'python',
);
const pythonCmd = fs.existsSync(venvPython) ? venvPython : isWin ? 'python' : 'python3';
const tempDbPath = path.join(os.tmpdir(), 'stackforge_playwright_smoke.sqlite').replace(/\\/g, '/');

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 45_000,
  fullyParallel: false,
  workers: 1,
  use: {
    baseURL: 'http://127.0.0.1:18745',
    headless: true,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    ...(isWin && !process.env.CI && fs.existsSync('C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe')
      ? { channel: 'chrome' }
      : {}),
  },
  webServer: {
    command: `"${pythonCmd}" -m uvicorn app.main:app --host 127.0.0.1 --port 18745`,
    cwd: path.resolve(__dirname, '..', 'backend'),
    url: 'http://127.0.0.1:18745/api/health',
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: {
      ...process.env,
      DATABASE_URL: `sqlite:///${tempDbPath}`,
      STACKFORGE_RUNTIME_MODE: 'LOCAL',
      STACKFORGE_DISABLE_SCHEDULER: '1',
    },
  },
});
