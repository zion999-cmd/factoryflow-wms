import { defineConfig } from '@playwright/test';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import base from './playwright.config';

if(!/^factoryflow_e2e_[a-z0-9_]+$/.test(process.env.FFWMS_E2E_DB??''))throw Error('需要独立管理验收库');
// Changes the active deployment. Keep this suite and its temporary destination separate.
process.env.FFWMS_TEST_MODEL_DIR??=mkdtempSync(join(tmpdir(),'ff-model-e2e-'));
export default defineConfig({...base,testDir:'./management',webServer:{
  ...base.webServer as {command:string},
  env:{FFWMS_AI_CONNECTIONS_FILE:join(process.env.FFWMS_TEST_MODEL_DIR,'local.toml'),FFWMS_AI_MODEL:'',FFWMS_AI_KEY:''}
}});
