import { expect } from '@playwright/test';
import { PASSWORD } from './console';

/** Create a role with an explicit permission set (the same management API the console uses). */
export async function role(page: import('@playwright/test').Page, auth: string, code: string,
                    name: string, permissions: string[]) {
  const created = await page.evaluate(async ({ auth, code, name, permissions }) => {
    const response = await fetch('/v1/admin/roles', {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ code, name, permissions }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, code, name, permissions });
  expect([200, 201, 409], JSON.stringify(created.body)).toContain(created.status);
}

/** Create a principal with a role, through the management API (environment set-up). */
export async function staff(page: import('@playwright/test').Page, auth: string,
                     principal: string, role: string,
                     scopes: { warehouses: number[]; owners: number[] }) {
  const created = await page.evaluate(async ({ auth, principal, password }) => {
    const response = await fetch('/v1/admin/principals', {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ code: principal, kind: 'user', password,
        display_name: principal }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, principal, password: PASSWORD });
  expect([200, 201, 409], JSON.stringify(created.body)).toContain(created.status);
  const granted = await page.evaluate(async ({ auth, principal, role }) => {
    const response = await fetch(`/v1/admin/principals/${principal}/roles`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ role_code: role }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, principal, role });
  expect([200, 201, 409], JSON.stringify(granted.body)).toContain(granted.status);
  // A post without a data scope cannot sign in at all: the scope is part of the authorisation,
  // not an optional filter (RP-01).
  const scoped = await page.evaluate(async ({ auth, principal, scopes }) => {
    const response = await fetch(`/v1/admin/principals/${principal}/scopes`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ warehouse_ids: scopes.warehouses, owner_ids: scopes.owners }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, principal, scopes });
  expect([200, 201], JSON.stringify(scoped.body)).toContain(scoped.status);
}
