import { useId, useState } from "react";
import { useNavigate } from "react-router";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Select } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { cellKey } from "@/features/visualizations/data";
import { useCreateDrillDown, useDrillDownOptions } from "@/features/visualizations/hooks";
import type { DrillDownView, FilterScalar } from "@/types/visualizations";
import { errorMessage } from "@/utils/errors";

export const SQL_GENERATION_PATH = "/admin/sql-generation";

export interface DrillDownState {
  drillDown: DrillDownView;
}

/**
 * Drill-down from a chart selection. The server checks the selection against the delivered result and builds a
 * new business question from it; that question then needs new SQL, a new security validation and a new approval
 * before anything runs. Nothing from the earlier query's approval is reused.
 */
export function DrillDownDialog({
  open,
  onClose,
  executionId,
  column,
  columnLabel,
  values,
  initial,
  describe,
}: {
  open: boolean;
  onClose: () => void;
  executionId: string;
  column: string;
  columnLabel: string;
  values: FilterScalar[];
  initial: FilterScalar | null;
  describe: (value: FilterScalar) => string;
}) {
  const id = useId();
  const navigate = useNavigate();
  const [value, setValue] = useState<FilterScalar | null>(initial ?? values[0] ?? null);
  const [breakdown, setBreakdown] = useState("");
  const options = useDrillDownOptions(open && value !== null ? { execution_id: executionId, column, value } : null);
  const create = useCreateDrillDown();
  const ready = options.data && value !== null;

  const submit = () => {
    if (value === null) return;
    create.mutate(
      { execution_id: executionId, column, value, breakdown: breakdown || null },
      { onSuccess: (view) => navigate(SQL_GENERATION_PATH, { state: { drillDown: view } satisfies DrillDownState }) },
    );
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Drill down"
      description="Ask a narrower follow-up question about one value. It becomes a new query with its own security check."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={!ready} loading={create.isPending}>
            Create follow-up question
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <label className="flex flex-col gap-1.5 text-sm font-medium text-fg-secondary" htmlFor={`${id}-value`}>
          {columnLabel}
          <Select
            id={`${id}-value`}
            value={value === null ? "" : cellKey(value)}
            onChange={(event) => {
              setBreakdown("");
              setValue(values.find((entry) => cellKey(entry) === event.target.value) ?? null);
            }}
          >
            {values.map((entry) => (
              <option key={cellKey(entry)} value={cellKey(entry)}>
                {describe(entry)}
              </option>
            ))}
          </Select>
        </label>

        {options.isPending && value !== null && <Skeleton className="h-16 w-full" />}
        {options.isError && <Alert tone="error">{errorMessage(options.error, "This selection cannot be drilled into.")}</Alert>}
        {options.data && (
          <>
            {options.data.breakdowns.length > 0 && (
              <label className="flex flex-col gap-1.5 text-sm font-medium text-fg-secondary" htmlFor={`${id}-breakdown`}>
                Break down by (optional)
                <Select id={`${id}-breakdown`} value={breakdown} onChange={(event) => setBreakdown(event.target.value)}>
                  <option value="">No breakdown</option>
                  {options.data.breakdowns.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.label}
                    </option>
                  ))}
                </Select>
              </label>
            )}
            <div className="rounded-md border border-line p-3 text-sm">
              <p className="text-xs font-medium text-fg-muted">Follow-up question</p>
              <p className="mt-0.5 text-fg">{options.data.suggested_question}</p>
              {breakdown && (
                <p className="mt-0.5 text-xs text-fg-muted">
                  Grouped by {options.data.breakdowns.find((option) => option.id === breakdown)?.label}
                </p>
              )}
            </div>
            <Alert tone="info">{options.data.notice}</Alert>
          </>
        )}
        {create.isError && <Alert tone="error">{errorMessage(create.error, "The follow-up question could not be created.")}</Alert>}
      </div>
    </Dialog>
  );
}
