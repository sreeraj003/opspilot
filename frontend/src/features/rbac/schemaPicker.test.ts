import { describe, expect, it } from "vitest";

import { emptyDraft } from "@/features/rbac/policyDraft";
import { filterColumnSuggestions, matchesTable, schemaCovers, selectAllTables, toggleTable } from "@/features/rbac/schemaPicker";
import { OUTLINE_TABLES } from "@/test/schemaFixtures";
import type { OutlineTable } from "@/types/schemaRegistry";

const [customers, orders] = OUTLINE_TABLES as [OutlineTable, OutlineTable];
const archived: OutlineTable = { ...customers, id: "archived", table_name: "archive", is_active: false };

describe("schema table picker", () => {
  it("matches policy tables as table or schema.table, case-insensitively, like the server", () => {
    expect(matchesTable("orders", orders)).toBe(true);
    expect(matchesTable("Sales.Orders", orders)).toBe(true);
    expect(matchesTable("finance.orders", orders)).toBe(false);
  });

  it("selects every active table, schema-qualified, with all columns", () => {
    const draft = selectAllTables(emptyDraft(), [...OUTLINE_TABLES, archived]);
    expect(draft.tables).toEqual(["sales.customers", "sales.orders"]);
    expect(draft.allColumns).toEqual({ "sales.customers": true, "sales.orders": true });
  });

  it("toggles tables and keeps an existing policy's spelling", () => {
    const draft = { ...emptyDraft(), tables: ["orders"], allColumns: { orders: false }, columns: { orders: ["id"] } };
    expect(toggleTable(draft, orders, true)).toBe(draft);
    const added = toggleTable(draft, customers, true);
    expect(added.tables).toEqual(["orders", "sales.customers"]);
    const removed = toggleTable(added, orders, false);
    expect(removed.tables).toEqual(["sales.customers"]);
    expect(removed.columns).toEqual({ "sales.customers": [] });
  });

  it("finds the schema that has every table of a policy", () => {
    expect(schemaCovers(OUTLINE_TABLES, ["orders", "sales.customers"])).toBe(true);
    expect(schemaCovers(OUTLINE_TABLES, ["orders", "payroll"])).toBe(false);
    expect(schemaCovers(OUTLINE_TABLES, [])).toBe(false);
  });

  it("suggests row filter columns, qualified when several tables are allowed", () => {
    const one = selectAllTables(emptyDraft(), [orders]);
    expect(filterColumnSuggestions(one, OUTLINE_TABLES)).toEqual(["id", "customer_id"]);
    const both = selectAllTables(emptyDraft(), OUTLINE_TABLES);
    expect(filterColumnSuggestions(both, OUTLINE_TABLES)).toContain("sales.customers.email");
  });
});
