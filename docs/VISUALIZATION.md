# Analytics visualization and interactive charts (Module 15)

Module 15 turns a delivered query result into charts. The backend decides **which** charts fit the result with fixed
rules (no AI call) and returns configurations that name result columns and presentation choices only. The browser
draws those configurations from the same rows the result view already shows. No chart is a data source, and no chart
interaction is a query or an authorization.

## Principles

- **Never invent data.** Configurations carry no rows. The browser plots the rows that Module 12 delivered for the same
  execution. Missing values are gaps or "No value", never zero. KPI values are the exact delivered cell text.
- **Result validation and permissions stay in force.** Every request loads the result through Module 12
  (`QueryExecutionService.result`), which re-authorizes delivery with the current Module 11 evaluation, checks result
  integrity against the stored metadata, and refuses failed, expired or withheld results. Withheld columns are never
  referenced, and an unknown column is refused without echoing its name.
- **Local filters are local.** Sorting and the category and date-range filters work on the delivered rows in the
  browser and are labelled as such. They never run a query, widen access or act as an authorization.
- **Drill-down is a new question.** A chart selection becomes a new `BusinessIntent` that goes through SQL generation
  (Module 10), the SQL security guard and a new approval (Module 11) before anything runs. Approvals are never reused.
- **One value axis.** Measures on different scales get separate charts, never a second y-axis.

## Pipeline

```
POST /ai/visualizations/generate {execution_id}
  1. Authorize: ai.visualization.use + ai.sql.execute; the execution is the user's own (others are 404)
  2. Load the result through Module 12 (re-authorized delivery, integrity check, expiry)
  3. Classify columns with Module 13 (dimension, time, measure, identifier ...) and the stored intent
  4. Recommend charts with deterministic rules (services/recommendation.py)
  5. Build configurations: titles, labels, axes, series, colour slots, sorting, KPI values, company formatting
  6. Validate each configuration against the result (validators/config_validator.py)
  7. Audit (ai_visualization_events: chart types and counts only, never values)
```

## Recommendation rules

| Result shape | Charts |
| --- | --- |
| No rows | none: an "empty" state that says it is not zero |
| Detail lookup, or no measures | table |
| One row | KPI cards (one per measure, at most 12) |
| Time dimension + measures | line chart (ordered periods, at least 2); several measures on the same scale: bars and lines on one axis (composed); on different scales: one line chart per measure; area as an alternative for non-negative values |
| Category dimension + measures | bar chart (horizontal for more than 8 categories or labels over 14 characters), sorted by value; donut (primary for shares and percentages, secondary otherwise) when the result is complete, values are non-negative and unique, total above 0 and 2 to 8 categories; measures on different scales get one bar chart each |
| Two or more measures, no dimension | scatter plot (at least 5 pairs) with a note that it shows association, not causation |
| Anything that does not fit | table, with the reason |

Pie and donut charts are never used for partial results, time periods, negative or missing values, duplicate labels
or too many categories. Too many categories, points or series fall back to a table. "Different scales" means a
different format (for example currency and count) or largest values that differ by a factor of 50 or more.

## Configuration

`VisualizationConfig` (`schemas/config.py`) is a strict Pydantic model (`extra="forbid"`) discriminated on
`chart_type`, with one model per type: `BarChartConfig` (orientation), `LineChartConfig`, `AreaChartConfig` (stacked),
`ComposedChartConfig`, `PieChartConfig`, `DonutChartConfig` (inner radius), `ScatterChartConfig` (label column),
`TableVisualizationConfig` (columns, page size) and `KPIConfig` (KPI items). Common fields: `config_version`, ids,
`title`, `description`, `x_axis`, `y_axis`, `series` (column, label, kind, colour slot 0 to 7, hidden),
`category_field`, `formatting` (locale, currency, timezone, a format per column), `legend`, `tooltip`, `sorting`,
`filters` (scope `local` only) and `metadata` (row counts, completeness, truncation notice, reason, primary, rank,
alternatives, notes, data time, limits).

Labels are checked for markup, script, template or SQL-like content. On save and update the server rebuilds the
server-owned parts (formatting, metadata, KPI values, alternatives) from the actual result and validates the whole
configuration: columns exist and are delivered, the chart type suits the data, KPI values match, the size is within
`AI_VIZ_MAX_CONFIG_BYTES`, and currency and locale match the company settings.

## Formatting

Locale, currency and timezone come from Module 13's company formatting settings (`business.locale`,
`business.currency`, or `BUSINESS_LOCALE` / `BUSINESS_CURRENCY`). No currency is assumed: without one, amounts are
plain decimals. Percent columns hold percentage points. Dates use the company timezone; period labels such as
`2026-11` stay as delivered.

## Limits

| Setting | Default | Meaning |
| --- | --- | --- |
| `AI_VIZ_MAX_CHART_POINTS` | 500 | Points drawn per chart (the rest are noted; the table shows the same rows) |
| `AI_VIZ_MAX_CATEGORIES` | 50 | Bar categories before a table is used |
| `AI_VIZ_MAX_PIE_CATEGORIES` | 8 | Pie and donut slices (also the palette size) |
| `AI_VIZ_MAX_SERIES` | 6 | Series per chart |
| `AI_VIZ_TABLE_PAGE_SIZE` | 50 | Table page size |
| `AI_VIZ_MAX_LABEL_LENGTH` | 60 | Title and label length |
| `AI_VIZ_MAX_CONFIG_BYTES` | 32768 | Saved configuration size |
| `AI_VIZ_MAX_SAVED_PER_EXECUTION` | 20 | Saved visualizations per user and execution |
| `AI_VIZ_RATE_LIMIT_PER_USER` | 30 | Generate and drill-down requests per minute |

Partial results (truncated or limit reached) are marked on every configuration and shown as a "Partial result" notice.

## Drill-down

1. `POST /ai/visualizations/drilldown/options` checks the selection (a time or category column of the result, a value
   that exists in it, no code-like content) and lists permitted groupings: string or boolean columns of the intent's
   tables and related tables that the user's data policy allows, excluding sensitive columns and keys (at most 25).
2. `POST /ai/visualizations/drilldown` builds a new intent: a period selection becomes the intent's time range on its
   date column; a category selection becomes an `equals` filter; an optional breakdown adds a dimension. The intent's
   references are re-authorized with Module 09, and it is stored as a new `business_intents` row.
3. The frontend opens SQL generation with that intent. The SQL is generated, validated and approved again before it
   runs.

## API (under `/api/v1/ai`)

All endpoints are authenticated, require `ai.visualization.use` **and** `ai.sql.execute`, work only on the user's own
executions, are audited and `no-store`.

| Endpoint | Purpose |
| --- | --- |
| `POST /visualizations/generate` | Recommended configurations for an execution (body: `execution_id` only; rows are rejected) |
| `GET /executions/{execution_id}/visualizations` | Saved visualizations for an execution |
| `POST /visualizations` | Save a configuration (rebuilt and validated by the server) |
| `GET /visualizations/{id}` | A saved visualization; `withheld` when the result is no longer available to you |
| `PATCH /visualizations/{id}` | Change title, description, chart type, sorting, local filters, legend or hidden series |
| `DELETE /visualizations/{id}` | Delete the saved settings (the result and audit remain) |
| `POST /visualizations/drilldown/options` | Check a selection and list breakdowns (creates nothing) |
| `POST /visualizations/drilldown` | Create the follow-up intent (201) |

Errors: `VISUALIZATION_EXECUTION_NOT_FOUND`, `VISUALIZATION_NOT_FOUND`, `VISUALIZATION_ANSWER_NOT_FOUND` (404);
`VISUALIZATION_EXECUTION_NOT_SUCCEEDED`, `VISUALIZATION_RESULT_UNAVAILABLE`, `VISUALIZATION_RESULT_INTEGRITY`,
`VISUALIZATION_SAVE_LIMIT`, `DRILLDOWN_CONTEXT_UNAVAILABLE`, `DRILLDOWN_NOT_SUPPORTED` (409);
`VISUALIZATION_CONFIG_INVALID`, `DRILLDOWN_SELECTION_INVALID` (422); `DRILLDOWN_NOT_PERMITTED` (403).

## Persistence and audit

- `ai_visualizations`: saved configurations (no rows, SQL or credentials) with result and query hashes, row count and
  truncation. A trigger keeps the execution, user and answer references fixed.
- `ai_visualization_events`: append-only (generated, saved, updated, deleted, rejected, withheld, drilldown created);
  chart types, counts and error categories only, never values or configurations.

Opening a saved visualization re-checks execution access; if permissions changed or the result expired, the
configuration is withheld.

## Frontend

`frontend/src/features/visualizations/`:

- Components: `ChartContainer`, `ChartLegend` (series toggles), `ChartTooltip` (exact formatted values),
  `ChartEmptyState`, `BarChart`, `LineChart`, `AreaChart`, `ComposedChart` (shared `CartesianChart`), `PieChart`,
  `DonutChart`, `ScatterChart`, `KPIStatCard`, `DataTableVisualization`, `LocalFilters`, `VisualizationRenderer`.
- `VisualizationView`: chart-type switch among the server's suitable alternatives, chart or table view, legend toggles,
  local sorting and category or date-range filters, fullscreen, save, and drill-down (click a bar, point or slice, or
  use the keyboard-accessible "Drill down" button).
- `VisualizationPanel`: shown in the execution result view for your own delivered results with `ai.visualization.use`
  and `ai.sql.execute`: KPI cards, primary charts, "More views", partial-result notice and saved visualizations. It
  takes only a delivered result, so a chat view can embed it for an execution.
- `DrillDownDialog`: selection, optional breakdown and the follow-up question; it opens SQL generation, which offers
  **Generate SQL** for the new intent.
- Colours: an 8-slot categorical palette (`--color-chart-1..8`, separate light and dark steps) assigned in fixed order,
  never cycled; a slice keeps its colour when others are filtered out.
- Recharts loads in its own chunk only when a result is charted.

The Module 13 answer panel no longer draws its own chart; charts live in this module so there is one chart system.

## Examples

Revenue by region (three regions, complete result): a vertical bar chart sorted by revenue, plus a secondary donut.
Monthly revenue: a line chart sorted by month. A single total: a KPI card with the exact value. Revenue and order
counts by region: two bar charts, one per measure.
