/**
 * Picking tables and columns for a data permission from an imported schema (Module 06 registry).
 *
 * The schema is only a picker: the saved policy keeps the existing format and
 * resource type (database_data). Tables chosen here are written schema-qualified
 * (``sales.orders``), which the server and the AI layer both match exactly, so a
 * table with the same name in another namespace is not granted by accident.
 * Older policies that name a bare table (``orders``) keep that spelling.
 */

import type { PolicyDraft } from "@/features/rbac/policyDraft";
import type { OutlineTable } from "@/types/schemaRegistry";

export function qualifiedName(table: OutlineTable): string {
  return `${table.schema_name}.${table.table_name}`;
}

/** True when a policy table name (``table`` or ``schema.table``) names this registry table, as the server matches it. */
export function matchesTable(policyTable: string, table: OutlineTable): boolean {
  const key = policyTable.toLowerCase();
  return key === table.table_name.toLowerCase() || key === qualifiedName(table).toLowerCase();
}

/** Tables an administrator can grant: the active tables of the schema. */
export function selectableTables(tables: OutlineTable[]): OutlineTable[] {
  return tables.filter((table) => table.is_active);
}

/** The spelling the draft uses for this registry table, if it is selected. */
export function draftTableFor(draft: PolicyDraft, table: OutlineTable): string | undefined {
  return draft.tables.find((name) => matchesTable(name, table));
}

/** The registry table a draft table name refers to, if any. */
export function outlineTableFor(tables: OutlineTable[], policyTable: string): OutlineTable | undefined {
  return tables.find((table) => matchesTable(policyTable, table));
}

/** True when every table named by the policy exists in the schema. */
export function schemaCovers(tables: OutlineTable[], policyTables: string[]): boolean {
  return policyTables.length > 0 && policyTables.every((name) => tables.some((table) => matchesTable(name, table)));
}

/** Every active table of the schema, with all of its columns: the default when a schema is chosen. */
export function selectAllTables(draft: PolicyDraft, tables: OutlineTable[]): PolicyDraft {
  const names = selectableTables(tables).map(qualifiedName);
  return {
    ...draft,
    tables: names,
    allColumns: Object.fromEntries(names.map((name) => [name, true])),
    columns: Object.fromEntries(names.map((name) => [name, []])),
  };
}

export function clearTables(draft: PolicyDraft): PolicyDraft {
  return { ...draft, tables: [], allColumns: {}, columns: {} };
}

/** Select or clear one registry table. A newly selected table allows all of its columns. */
export function toggleTable(draft: PolicyDraft, table: OutlineTable, checked: boolean): PolicyDraft {
  const existing = draftTableFor(draft, table);
  if (checked) {
    if (existing) return draft;
    const name = qualifiedName(table);
    return {
      ...draft,
      tables: [...draft.tables, name],
      allColumns: { ...draft.allColumns, [name]: true },
      columns: { ...draft.columns, [name]: [] },
    };
  }
  if (!existing) return draft;
  const allColumns = { ...draft.allColumns };
  const columns = { ...draft.columns };
  delete allColumns[existing];
  delete columns[existing];
  return { ...draft, tables: draft.tables.filter((name) => name !== existing), allColumns, columns };
}

/** Column names to suggest for row filters, written the way the filter needs them. */
export function filterColumnSuggestions(draft: PolicyDraft, tables: OutlineTable[]): string[] {
  const qualify = draft.tables.length > 1;
  return draft.tables.flatMap((name) => {
    const table = outlineTableFor(tables, name);
    if (!table) return [];
    return table.columns.filter((column) => column.is_active).map((column) => (qualify ? `${name}.${column.column_name}` : column.column_name));
  });
}
