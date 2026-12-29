import { defineConfig, devices } from '@playwright/test';

/**
 * Browser acceptance run against the *real* product deployment shape:
 * FastAPI serving the built React assets, PostgreSQL holding real business facts.
 *
 * The database is prepared by `e2e/prepare-db.sh` (clean schema + two bootstrap accounts).
 * Business master data is created through the UI; stock is arranged through the real API,
 * because inbound operation screens belong to P0006.3.
 */
const PORT = Number(process.env.FFWMS_E2E_PORT ?? 8011);
const DB_URL = process.env.FFWMS_E2E_DATABASE_URL;
if (!DB_URL) throw new Error('请使用 ./wms browser 或显式指定独立浏览器测试库');

const device={ ...devices['Desktop Chrome'],hasTouch:process.env.FFWMS_FIELD_TEST==='1' };
// The installed shell is verified before any warehouse exists. Business scenarios share
// the same database afterwards, including workflows which create the first warehouse.
const fresh=/ui-cleanliness\.spec\.ts$/;
// The first-install journey creates EA, verifies the first owner and checks the
// first stock sample. Keep its data for the remaining journeys.
const installation=/web-console\.spec\.ts$/;

export default defineConfig({
  testDir: './e2e',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  retries: 0,
  workers: 1,
  // Each stage keeps its own evidence folder; FFWMS_EVIDENCE selects it (default P0006.1).
  reporter: [['list'], ['html', {
    outputFolder: `../docs/evidence/${process.env.FFWMS_EVIDENCE ?? 'p0006.1'}/playwright-report`,
    open: 'never',
  }]],
  outputDir: `../docs/evidence/${process.env.FFWMS_EVIDENCE ?? 'p0006.1'}/test-results`,
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    locale: 'zh-CN',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    video: 'off',
  },
  projects: [
    {name:'empty-site',use:device,testMatch:fresh},
    {name:'installation',use:device,testMatch:installation,dependencies:['empty-site']},
    {name:'chromium',use:device,testIgnore:[fresh,installation],dependencies:['installation']},
  ],
  webServer: {
    env: { FFWMS_DATABASE_URL: DB_URL, FFWMS_AUTH: "database" },
    command: [
      'cd ../backend &&',

      process.env.FFWMS_E2E_ISOLATED === '1' ? 'FFWMS_WEB_DIST="${FFWMS_WEB_DIST:?missing isolated Web build}"' : 'FFWMS_WEB_DIST=../web/dist',
      `.venv/bin/uvicorn factoryflow.main:create_app --factory --host 127.0.0.1 --port ${PORT}`,
    ].join(' '),
    url: `http://127.0.0.1:${PORT}/health`,
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
