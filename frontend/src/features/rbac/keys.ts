/** Identifier rules shared by the role and permission forms (mirrors backend/app/models/rbac.py). */

export const KEY_PATTERN = /^[a-z][a-z0-9_]*([.:-][a-z0-9_]+)*$/;

/** Granted only through the built-in Administrator role, never to other roles or directly. The server also
 * reports this per permission (administrator_only); this list is the fallback. */
export const ADMINISTRATOR_ONLY = new Set(["administration.manage"]);

/** A key suggestion derived from a display name: "Regional Manager" -> "regional_manager". */
export function slugify(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .replace(/^[^a-z]+/, "")
    .slice(0, 100);
}

/** The order use-case groups are shown in (matches backend/app/core/authorization.py PermissionGroup). */
export const PERMISSION_GROUPS = ["Use OpsPilot", "Data access", "Data sources", "Monitoring", "Administration", "Other access"] as const;

const GROUP_HINTS: Record<string, string> = {
  "Use OpsPilot": "What people can do in chat.",
  "Data access": "Which tables, columns and rows people can ask about.",
  "Data sources": "Schemas, connectors and business terms.",
  Monitoring: "Audit log, usage and AI provider status.",
  Administration: "Users, roles, permissions and settings.",
  "Other access": "Other custom permissions.",
};

export function groupHint(group: string): string {
  return GROUP_HINTS[group] ?? "";
}

/** Splits permissions into use-case groups, in display order. Items keep their order within a group. */
export function groupPermissions<T extends { group?: string; resource_type: string; is_system: boolean }>(items: T[]): { group: string; items: T[] }[] {
  const byGroup = new Map<string, T[]>();
  for (const item of items) {
    const group = item.group || (item.resource_type === "database_data" ? "Data access" : item.is_system ? "Administration" : "Other access");
    const list = byGroup.get(group) ?? [];
    list.push(item);
    byGroup.set(group, list);
  }
  const order = (group: string) => {
    const index = (PERMISSION_GROUPS as readonly string[]).indexOf(group);
    return index === -1 ? PERMISSION_GROUPS.length : index;
  };
  return [...byGroup.entries()].sort(([a], [b]) => order(a) - order(b) || a.localeCompare(b)).map(([group, list]) => ({ group, items: list }));
}
