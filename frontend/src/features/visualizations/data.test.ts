import { describe, expect, it } from "vitest";

import { chartColor } from "@/features/visualizations/colors";
import { applyFilters, chartRows, plotNumber, preparedRows, sortRows, switchChartType, switchableTypes } from "@/features/visualizations/data";
import { axisFormatter, formatCell } from "@/features/visualizations/format";
import { FORMATTING, makeBarConfig, makeMetadata, makeRegionResult } from "@/test/visualizationFixtures";

describe("chart data", () => {
  it("plots only delivered numbers and keeps missing values as gaps", () => {
    expect(plotNumber("125000.50")).toBe(125000.5);
    expect(plotNumber(42)).toBe(42);
    expect(plotNumber(null)).toBeNull();
    expect(plotNumber("n/a")).toBeNull();
    expect(plotNumber(Number.NaN)).toBeNull();
    const rows = chartRows(makeBarConfig(), makeRegionResult().rows);
    expect(rows.map((row) => [row.x, row.values.revenue])).toEqual([
      ["Kerala", 125000.5],
      ["Goa", 42000],
      ["Delhi", null],
    ]);
    expect(rows[0]!.raw.revenue).toBe("125000.50");
  });

  it("applies local filters and sorting to the delivered rows only", () => {
    const rows = makeRegionResult().rows;
    expect(applyFilters(rows, [{ column: "region", operator: "in", values: ["Goa", "Delhi"], scope: "local" }])).toHaveLength(2);
    expect(applyFilters(rows, [{ column: "orders", operator: "between", values: [10, 30], scope: "local" }]).map((r) => r.region)).toEqual(["Goa"]);
    expect(applyFilters(rows, [{ column: "revenue", operator: "between", values: [0, 1e9], scope: "local" }])).toHaveLength(2);
    expect(sortRows(rows, { column: "revenue", direction: "asc" }).map((r) => r.region)).toEqual(["Goa", "Kerala", "Delhi"]);
    expect(sortRows(rows, { column: "revenue", direction: "desc" }).map((r) => r.region)).toEqual(["Kerala", "Goa", "Delhi"]);
    expect(rows.map((r) => r.region)).toEqual(["Kerala", "Goa", "Delhi"]); // never mutated
  });

  it("caps plotted points at the configured limit and says so", () => {
    const config = makeBarConfig({ sorting: null, metadata: makeMetadata({ limits: { max_chart_points: 2, max_categories: 50, max_series: 6, table_page_size: 50 } }) });
    expect(preparedRows(config, makeRegionResult())).toMatchObject({ capped: true, total: 3 });
    expect(preparedRows(config, makeRegionResult()).rows).toHaveLength(2);
  });

  it("switches only among the server's suitable chart types", () => {
    const bar = makeBarConfig();
    expect(switchableTypes(bar, bar)).toEqual(["bar", "donut", "table"]);
    const donut = switchChartType(bar, "donut");
    expect(donut).toMatchObject({ chart_type: "donut", category_field: "region", x_axis: null, inner_radius_percent: 60 });
    expect(donut.series[0]!.kind).toBe("slice");
    expect("orientation" in donut).toBe(false);
    const table = switchChartType(bar, "table");
    expect(table).toMatchObject({ chart_type: "table", columns: ["region", "revenue"] });
  });

  it("uses fixed palette slots without cycling", () => {
    expect(chartColor(0)).toBe("var(--color-chart-1)");
    expect(chartColor(7)).toBe("var(--color-chart-8)");
    expect(chartColor(12)).toBe("var(--color-chart-8)");
  });
});

describe("chart formatting", () => {
  it("never assumes a currency and never shows a missing value as zero", () => {
    expect(formatCell("125000.50", FORMATTING, { format: "decimal", decimals: 2 })).toBe("125,000.50");
    expect(formatCell("125000.50", FORMATTING, { format: "currency", decimals: 2 })).toBe("125,000.50");
    expect(formatCell(null, FORMATTING, { format: "decimal", decimals: 2 })).toBe("No value");
    expect(formatCell(true, FORMATTING, { format: "text", decimals: null })).toBe("Yes");
  });

  it("uses the company's locale and currency, and reads percentages as points", () => {
    const euro = { ...FORMATTING, locale: "de-DE", currency: "EUR" };
    expect(formatCell("125000.5", euro, { format: "currency", decimals: 2 })).toMatch(/125\.000,50\s€/);
    expect(formatCell("12.5", FORMATTING, { format: "percentage", decimals: 1 })).toBe("12.5%");
    expect(axisFormatter(euro, { format: "currency", decimals: 2 })(1_500_000)).toContain("€");
    expect(axisFormatter(FORMATTING, { format: "decimal", decimals: 2 })(1_500_000)).toBe("1.5M");
  });

  it("keeps the exact digits of large decimals", () => {
    expect(formatCell("12345678901234567.25", FORMATTING, { format: "decimal", decimals: 2 })).toBe("12,345,678,901,234,567.25");
  });
});
