import { ChartColumn, Maximize2, Save, Table2 } from "lucide-react";
import { useMemo, useState } from "react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { TextField } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { useToast } from "@/components/ui/toastContext";
import { ExportMenu, type ExportChoice } from "@/features/exports/ExportMenu";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { DrillDownDialog } from "@/features/visualizations/DrillDownDialog";
import { ChartContainer } from "@/features/visualizations/components/ChartContainer";
import { ChartLegend, type LegendEntry } from "@/features/visualizations/components/ChartLegend";
import { DataTableVisualization } from "@/features/visualizations/components/DataTableVisualization";
import { LocalFilters } from "@/features/visualizations/components/LocalFilters";
import { VisualizationRenderer } from "@/features/visualizations/components/VisualizationRenderer";
import { cellKey, distinctValues, isCartesian, preparedRows, switchChartType, switchableTypes, xColumn, type ChartRow } from "@/features/visualizations/data";
import { columnFormat, labelText } from "@/features/visualizations/format";
import { useSaveVisualization, useUpdateVisualization } from "@/features/visualizations/hooks";
import { CHART_TYPE_LABEL } from "@/features/visualizations/labels";
import type { QueryExecutionResult } from "@/types/queryExecution";
import type { ChartType, FilterScalar, UpdateVisualizationRequest, VisualizationConfig } from "@/types/visualizations";
import { errorMessage } from "@/utils/errors";


const DRILLABLE: ChartType[] = ["bar", "line", "area", "composed", "pie", "donut"];

function scalar(value: unknown): value is FilterScalar {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

/**
 * One visualization with its interactions: chart-type switch among the server's suitable alternatives, chart or
 * table view, legend toggles, local sorting and filters, fullscreen, save, and drill-down. Everything is drawn from
 * the delivered rows of `result`; saving sends the configuration only, which the server rebuilds and re-validates.
 */
export function VisualizationView({
  original,
  result,
  answerId = null,
  savedId = null,
}: {
  original: VisualizationConfig;
  result: QueryExecutionResult;
  answerId?: string | null;
  /** When set, saving updates this saved visualization instead of creating a new one. */
  savedId?: string | null;
}) {
  const { hasPermission } = usePermissions();
  const [config, setConfig] = useState(original);
  const [mode, setMode] = useState<"chart" | "table">("chart");
  const [fullscreen, setFullscreen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState(original.title);
  const [drill, setDrill] = useState<{ value: FilterScalar | null } | null>(null);
  const toast = useToast();
  const save = useSaveVisualization();
  const update = useUpdateVisualization();

  const prepared = useMemo(() => preparedRows(config, result), [config, result]);
  const x = xColumn(config);
  const xSpec = columnFormat(config.formatting, x ?? "");
  const xLabel = config.x_axis?.label ?? x ?? "";
  const types = switchableTypes(config, original);
  const canDrill = Boolean(x) && DRILLABLE.includes(config.chart_type) && hasPermission("ai.sql.generate");
  const isChart = config.chart_type !== "table" && config.chart_type !== "kpi";
  const tableColumns =
    config.chart_type === "table"
      ? config.columns
      : [...new Set([x, config.chart_type === "scatter" ? config.label_column : null, config.x_axis?.column, ...config.series.map((s) => s.column)].filter((c): c is string => Boolean(c)))];

  const legend: LegendEntry[] =
    isCartesian(config.chart_type) && config.series.length > 1
      ? config.series.map((series) => ({ id: series.column, label: series.label, slot: series.color_index, hidden: series.hidden }))
      : (config.chart_type === "pie" || config.chart_type === "donut") && config.category_field
        ? distinctValues(result.rows, config.category_field)
            .map((value, index) => ({ value, index }))
            .filter(({ value }) => prepared.rows.some((row) => cellKey(row[config.category_field!]) === cellKey(value)))
            .map(({ value, index }) => ({ id: cellKey(value), label: labelText(value, config.formatting, xSpec), slot: index }))
        : [];
  const toggleSeries = (column: string) => {
    const series = config.series.map((entry) => (entry.column === column ? { ...entry, hidden: !entry.hidden } : entry));
    if (series.every((entry) => entry.hidden)) return; // at least one series stays visible
    setConfig({ ...config, series });
  };

  const onSelect = canDrill
    ? (row: ChartRow) => {
        if (scalar(row.xRaw)) setDrill({ value: row.xRaw });
      }
    : undefined;

  const saved = () => {
    setSaving(false);
    toast.notify({ tone: "success", title: savedId ? "Visualization updated" : "Visualization saved" });
  };

  const persist = () => {
    const body = { ...config, title: title.trim() || config.title } as VisualizationConfig;
    if (savedId) {
      const changes: UpdateVisualizationRequest = {
        title: body.title,
        chart_type: body.chart_type,
        filters: body.filters,
        legend: body.legend,
        hidden_series: body.series.filter((entry) => entry.hidden).map((entry) => entry.column),
        ...(body.sorting ? { sorting: body.sorting } : { clear_sorting: true }),
      };
      update.mutate({ id: savedId, changes }, { onSuccess: saved });
    } else {
      save.mutate({ execution_id: config.execution_id, answer_id: answerId, config: body }, { onSuccess: saved });
    }
  };
  const persisting = save.isPending || update.isPending;

  // Exports use the saved chart (by id) or the server's recommended chart of this type; the server re-validates it
  // against the re-authorized result. Local, unsaved changes are not part of an export.
  const canExport = result.can_export && hasPermission("ai.sql.result.export");
  const changed = config !== original;
  const exportedType = changed ? original.chart_type : config.chart_type;
  const exportTarget = savedId ? { visualization_id: savedId } : { execution_id: config.execution_id, chart_type: exportedType };
  const exportChoices: ExportChoice[] = [
    { id: "pdf", label: "Chart as PDF", request: { source_type: "visualization", format: "pdf", ...exportTarget } },
    ...(exportedType === "table"
      ? []
      : [{ id: "png", label: "Chart as PNG image", request: { source_type: "visualization" as const, format: "png" as const, ...exportTarget } }]),
  ];
  const persistError = save.error ?? update.error;

  const toolbar = (
    <>
      {types.length > 1 && (
        <Select
          size="sm"
          aria-label="Chart type"
          value={config.chart_type}
          onChange={(event) => {
            setMode("chart");
            setConfig(switchChartType(config, event.target.value as ChartType));
          }}
        >
          {types.map((type) => (
            <option key={type} value={type}>
              {CHART_TYPE_LABEL[type]}
            </option>
          ))}
        </Select>
      )}
      {isChart && (
        <Button size="sm" variant="ghost" aria-pressed={mode === "table"} onClick={() => setMode(mode === "chart" ? "table" : "chart")}>
          {mode === "chart" ? <Table2 aria-hidden="true" className="h-4 w-4" /> : <ChartColumn aria-hidden="true" className="h-4 w-4" />}
          {mode === "chart" ? "Show table" : "Show chart"}
        </Button>
      )}
      <Button size="icon-sm" variant="ghost" aria-label="Open full screen" title="Full screen" onClick={() => setFullscreen(true)}>
        <Maximize2 aria-hidden="true" className="h-4 w-4" />
      </Button>
      <Button size="sm" variant="secondary" onClick={() => setSaving(true)}>
        <Save aria-hidden="true" className="h-4 w-4" /> {savedId ? "Save changes" : "Save"}
      </Button>
      {canExport && <ExportMenu choices={exportChoices} note={changed ? `Exports the ${savedId ? "saved" : "recommended"} chart. Save first to include your changes.` : undefined} />}
    </>
  );

  const body = (height: number) =>
    mode === "table" && isChart ? (
      <DataTableVisualization columns={tableColumns} rows={prepared.rows} formatting={config.formatting} label={`${config.title} data`} />
    ) : (
      <VisualizationRenderer config={config} rows={prepared.rows} result={result} height={height} onSelect={onSelect} />
    );

  const notices = (
    <div className="space-y-2">
      {legend.length > 0 && mode === "chart" && (
        <ChartLegend entries={legend} onToggle={isCartesian(config.chart_type) ? toggleSeries : undefined} />
      )}
      {prepared.capped && (
        <p className="text-xs text-fg-muted">
          Showing the first {prepared.rows.length} of {prepared.total} rows; a chart draws at most {config.metadata.limits.max_chart_points} points. The table shows the same rows.
        </p>
      )}
      {config.metadata.notes.map((note) => (
        <p key={note} className="text-xs text-fg-muted">
          {note}
        </p>
      ))}
      {canDrill && mode === "chart" && (
        <Button size="sm" variant="ghost" onClick={() => setDrill({ value: null })}>
          Drill down into a {xLabel.toLowerCase() || "value"}…
        </Button>
      )}
    </div>
  );

  const filters = isChart || config.chart_type === "table" ? (
    <LocalFilters
      config={config}
      result={result}
      onSorting={(sorting) => setConfig({ ...config, sorting })}
      onFilters={(next) => setConfig({ ...config, filters: next })}
    />
  ) : null;

  const drillValues = x ? distinctValues(result.rows, x).filter(scalar) : [];

  return (
    <>
      <ChartContainer title={config.title} description={config.description ?? config.metadata.reason} chartType={config.chart_type} toolbar={toolbar} footer={notices}>
        {config.chart_type !== "kpi" && filters}
        {body(280)}
      </ChartContainer>

      <Dialog open={fullscreen} onClose={() => setFullscreen(false)} title={config.title} description={config.metadata.reason} size="full">
        <div className="space-y-3">
          {config.chart_type !== "kpi" && filters}
          {body(520)}
          {notices}
        </div>
      </Dialog>

      <Dialog
        open={saving}
        onClose={() => setSaving(false)}
        title={savedId ? "Save changes" : "Save visualization"}
        description="Only the chart settings are saved. Opening it later draws the result again with your data permissions at that time."
        footer={
          <>
            <Button variant="secondary" onClick={() => setSaving(false)}>
              Cancel
            </Button>
            <Button onClick={persist} loading={persisting}>
              Save
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <TextField label="Title" value={title} maxLength={120} onChange={(event) => setTitle(event.target.value)} />
          {persistError && <Alert tone="error">{errorMessage(persistError, "The visualization could not be saved.")}</Alert>}
        </div>
      </Dialog>

      {drill && x && (
        <DrillDownDialog
          open
          onClose={() => setDrill(null)}
          executionId={config.execution_id}
          column={x}
          columnLabel={xLabel}
          values={drillValues}
          initial={drill.value}
          describe={(value) => labelText(value, config.formatting, xSpec)}
        />
      )}
    </>
  );
}
