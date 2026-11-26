import { fileURLToPath } from 'node:url';
import { defineConfig } from 'playwright/test';

const root = fileURLToPath(new URL('../../', import.meta.url));
const python = process.platform === 'win32' ? '.venv\\Scripts\\python.exe' : '.venv/bin/python';
const baseURL = 'http://127.0.0.1:18641';

export default defineConfig({
  testDir: '.',
  testMatch: 'clinic.e2e.mjs',
  outputDir: '../test-results',
  workers: 1,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: 'list',
  use: {
    baseURL,
    launchOptions: {
      executablePath: process.env.CLINIC_TEST_CHROMIUM || undefined,
      args: [
        '--allow-loopback-in-peer-connection',
        '--disable-features=WebRtcHideLocalIpsWithMdns,WebRtcLocalNetworkAccessChecks',
        '--autoplay-policy=no-user-gesture-required',
        '--disable-background-networking',
      ],
    },
  },
  webServer: {
    cwd: root,
    command: python + ' -m backend.tests.browser_clinic',
    url: baseURL + '/api/health',
    reuseExistingServer: false,
    timeout: 45_000,
    env: { HTTP_PROXY: '', HTTPS_PROXY: '', ALL_PROXY: '', http_proxy: '', https_proxy: '', all_proxy: '' },
  },
});