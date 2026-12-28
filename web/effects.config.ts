import { defineConfig } from '@playwright/test';
import base from './playwright.config';

if (!process.env.FFWMS_EFFECTS) throw Error('需要独立的动作观察文件');
const server = base.webServer as {command:string};
export default defineConfig({...base, webServer:{
  ...server, command: server.command.replace('factoryflow.main:create_app', '--app-dir tests p0008_effect_probe:browser')
}});
