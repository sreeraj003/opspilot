import { useMemo, useState } from "react";

import { Table, TableBody, TableCell, TableHead, TableHeaderCell, TableRow } from "@/components/ui/Table";
import type { Row } from "@/features/visualizations/data";
import { columnFormat, formatCell } from "@/features/visualizations/format";
import { Pagination } from "@/features/rbac/components";
import type { FormattingSpec } from "@/types/visualizations";
import { cn } from "@/utils/cn";

const NUMERIC = new Set(["currency", "percentage", "integer", "decimal", "count"]);

/** The delivered rows behind a chart, paged, with the company's formatting. Also the accessible view of every chart. */
export function DataTableVisualization({
  columns,
  rows,
  formatting,
  pageSize = 25,
  label,
}: {
  columns: string[];
  rows: Row[];
  formatting: FormattingSpec;
  pageSize?: number;
  label: string;
}) {
  const [page, setPage] = useState(0);
  const pages = Math.max(1, Math.ceil(rows.length / pageSize));
  const current = Math.min(page, pages - 1);
  const visible = useMemo(() => rows.slice(current * pageSize, (current + 1) * pageSize), [rows, current, pageSize]);
  const formats = useMemo(() => Object.fromEntries(columns.map((column) => [column, columnFormat(formatting, column)])), [columns, formatting]);
  if (rows.length === 0) return <p className="text-sm text-fg-muted">No rows match the local filters.</p>;
  return (
    <div className="space-y-2">
      <div className="max-w-full overflow-x-auto rounded-md border border-line">
        <Table aria-label={label}>
          <TableHead>
            <TableRow>
              {columns.map((column) => (
                <TableHeaderCell key={column} className={cn(NUMERIC.has(formats[column]!.format) && "text-right")}>
                  <span className="font-mono">{column}</span>
                </TableHeaderCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {visible.map((row, index) => (
              <TableRow key={current * pageSize + index}>
                {columns.map((column) => (
                  <TableCell
                    key={column}
                    className={cn("whitespace-nowrap", NUMERIC.has(formats[column]!.format) && "text-right tabular-nums", (row[column] ?? null) === null && "text-fg-muted")}
                  >
                    {formatCell(row[column], formatting, formats[column]!)}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {rows.length > pageSize && <Pagination page={current} pageSize={pageSize} total={rows.length} onPage={setPage} itemLabel={`${label} rows`} />}
    </div>
  );
}
