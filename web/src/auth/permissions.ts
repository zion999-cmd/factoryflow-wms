/**
 * Permission checks are *UI hints*, never a security boundary.
 *
 * Every capability call is authorised again on the server (and object authorisation is done
 * inside the handler). Hiding a button only avoids a pointless 403; it does not protect
 * anything. The permission list itself comes from `/v1/auth/me`, not from a local role name.
 */
export interface PermissionSet {
  permissions: string[];
  globalScope: boolean;
}

export function can(permissions: string[], permission: string): boolean {
  return permissions.includes(permission);
}

export function canAny(permissions: string[], required: string[]): boolean {
  return required.some((item) => permissions.includes(item));
}

export function canAll(permissions: string[], required: string[]): boolean {
  return required.every((item) => permissions.includes(item));
}
