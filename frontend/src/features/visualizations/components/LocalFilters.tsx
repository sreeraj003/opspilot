import { useId, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Select } from "@/components/ui/Input";
import { cellKey, distinctValues, sortRows, xColumn } from "@/features/visualizations/data";
import { columnFormat, labelText } from "@/features/visualizations/format";
import type { QueryExecutionResult } from "@/types/queryExecution";
import type { FilterScalar, LocalFilter, SortingSpec, VisualizationConfig } from "@/types/visualizations";

const MAX_FILTER_VALUES = 200;

function scalar(value: unknown): value is FilterScalar {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

/**
 * Sorting and the category / date-range filters. They work on the rows already delivered to this browser and are
 * labelled as local: they never run a query, widen or narrow data access, or act as an authorization.
 */
export function LocalFilters({
  config,
  result,
  onSorting,
  onFilters,
}: {
  config: VisualizationConfig;
  result: QueryExecutionResult;
  onSorting: (sorting: SortingSpec | null) => void;
  onFilters: (filters: LocalFilter[]) => void;
}) {
  const id = useId();
  const [showCategories, setShowCategories] = useState(false);
  const x = xColumn(config);
  const xSpec = columnFormat(config.formatting, x ?? "");
  const isTime = config.x_axis?.scale === "time";
  const values = x ? distinctValues(result.rows, x).filter(scalar).slice(0, MAX_FILTER_VALUES) : [];
  const ordered = isTime && x ? sortRows(values.map((value) => ({ [x]: value })), { column: x, direction: "asc" }).map((row) => row[x] as FilterScalar) : values;
  const filter = config.filters.find((entry) => entry.column === x);
  const sortable = [...new Set([x, ...config.series.map((entry) => entry.column)].filter((c): c is string => Boolean(c)))];
  const label = (column: string) =>
    column === x ? (config.x_axis?.label ?? column) : (config.series.find((entry) => entry.column === column)?.label ?? column);

  const setFilter = (next: LocalFilter | null) => onFilters([...config.filters.filter((entry) => entry.column !== x), ...(next ? [next] : [])]);
  const selected = new Set(filter?.operator === "in" ? filter.values.map((value) => cellKey(value)) : values.map((value) => cellKey(value)));
  const toggle = (value: FilterScalar) => {
    if (!x) return;
    const next = new Set(selected);
    if (next.has(cellKey(value))) next.delete(cellKey(value));
    else next.add(cellKey(value));
    const kept = values.filter((entry) => next.has(cellKey(entry)));
    setFilter(kept.length === values.length ? null : { column: x, operator: "in", values: kept, scope: "local" });
  };
  const [from, to] = filter?.operator === "between" ? filter.values : [ordered[0], ordered[ordered.length - 1]];
  const setRange = (start: string, end: string) => {
    if (!x) return;
    const a = ordered.find((value) => cellKey(value) === start);
    const b = ordered.find((value) => cellKey(value) === end);
    if (a === undefined || b === undefined) return;
    const full = cellKey(a) === cellKey(ordered[0]) && cellKey(b) === cellKey(ordered[ordered.length - 1]);
    setFilter(full ? null : { column: x, operator: "between", values: [a, b], scope: "local" });
  };
  const sortValue = config.sorting ? `${config.sorting.column}|${config.sorting.direction}` : "";

  return (
    <div className="space-y-2 rounded-md bg-surface-muted px-3 py-2" role="group" aria-label="Local filters">
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-fg-muted" htmlFor={`${id}-sort`}>
          Sort
          <Select
            id={`${id}-sort`}
            size="sm"
            value={sortValue}
            onChange={(event) => {
              const [column, direction] = event.target.value.split("|");
              onSorting(column ? { column, direction: direction === "asc" ? "asc" : "desc" } : null);
            }}
          >
            <option value="">As delivered</option>
            {sortable.flatMap((column) => [
              <option key={`${column}-asc`} value={`${column}|asc`}>{`${label(column)}, ascending`}</option>,
              <option key={`${column}-desc`} value={`${column}|desc`}>{`${label(column)}, descending`}</option>,
            ])}
          </Select>
        </label>
        {x && isTime && ordered.length > 1 && (
          <>
            <label className="flex flex-col gap-1 text-xs text-fg-muted" htmlFor={`${id}-from`}>
              From
              <Select id={`${id}-from`} size="sm" value={cellKey(from)} onChange={(event) => setRange(event.target.value, cellKey(to))}>
                {ordered.map((value) => (
                  <option key={cellKey(value)} value={cellKey(value)}>{labelText(value, config.formatting, xSpec)}</option>
                ))}
              </Select>
            </label>
            <label className="flex flex-col gap-1 text-xs text-fg-muted" htmlFor={`${id}-to`}>
              To
              <Select id={`${id}-to`} size="sm" value={cellKey(to)} onChange={(event) => setRange(cellKey(from), event.target.value)}>
                {ordered.map((value) => (
                  <option key={cellKey(value)} value={cellKey(value)}>{labelText(value, config.formatting, xSpec)}</option>
                ))}
              </Select>
            </label>
          </>
        )}
        {x && !isTime && values.length > 1 && (
          <Button size="sm" variant="secondary" aria-expanded={showCategories} onClick={() => setShowCategories((open) => !open)}>
            {filter ? `Categories (${selected.size} of ${values.length})` : "Categories"}
          </Button>
        )}
        {(config.filters.length > 0 || config.sorting) && (
          <Button size="sm" variant="ghost" onClick={() => { onFilters([]); onSorting(null); }}>
            Reset
          </Button>
        )}
      </div>
      {showCategories && x && !isTime && (
        <fieldset className="grid max-h-48 gap-1.5 overflow-y-auto sm:grid-cols-2 lg:grid-cols-3">
          <legend className="sr-only">Categories shown</legend>
          {values.map((value) => (
            <Checkbox key={cellKey(value)} label={labelText(value, config.formatting, xSpec)} checked={selected.has(cellKey(value))} onChange={() => toggle(value)} />
          ))}
        </fieldset>
      )}
      <p className="text-xs text-fg-muted">
        Local filters only change what this chart shows from the rows already delivered. They do not run a new query or change anyone's data access.
      </p>
    </div>
  );
}
