import { Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Checkbox } from "@/components/ui/Checkbox";
import { TextField } from "@/components/ui/Field";
import { useToast } from "@/components/ui/toastContext";
import { useExportConfig, useRunExportCleanup, useUpdateExportConfig } from "@/features/exports/hooks";
import { ALL_FORMATS, FORMAT_LABEL } from "@/features/exports/labels";
import type { ExportConfig, ExportConfigValues, ExportFormat } from "@/types/exports";
import { errorMessage } from "@/utils/errors";

/** Module 16's export limits and retention, edited from the installation settings (Module 17). */

const NUMBER_FIELDS: { key: Exclude<keyof ExportConfigValues, "enabled_formats">; label: string; hint: string; min: number; max: number }[] = [
  { key: "retention_hours", label: "Keep files for (hours)", hint: "Files are deleted automatically after this.", min: 1, max: 720 },
  { key: "max_rows", label: "Most rows per export", hint: "Larger results are refused.", min: 1, max: 1_000_000 },
  { key: "max_file_bytes", label: "Largest file (bytes)", hint: "Generation stops and fails above this size.", min: 10_240, max: 524_288_000 },
  { key: "max_generation_seconds", label: "Generation time limit (seconds)", hint: "A slower export fails.", min: 5, max: 1800 },
  { key: "pdf_max_table_rows", label: "Most table rows in a PDF", hint: "The PDF says when rows were left out.", min: 10, max: 20_000 },
  { key: "background_threshold_rows", label: "Background above (rows)", hint: "Larger exports are generated in the background.", min: 0, max: 1_000_000 },
];

function ExportSettingsForm({ config, canManage }: { config: ExportConfig; canManage: boolean }) {
  const [values, setValues] = useState<ExportConfigValues>(config.values);
  const update = useUpdateExportConfig();
  const cleanup = useRunExportCleanup();
  const toast = useToast();

  const submit = (event: FormEvent) => {
    event.preventDefault();
    update.mutate(values, { onSuccess: () => toast.notify({ tone: "success", title: "Export settings saved" }) });
  };
  const toggleFormat = (format: ExportFormat, on: boolean) =>
    setValues((current) => ({
      ...current,
      enabled_formats: on ? ALL_FORMATS.filter((f) => f === format || current.enabled_formats.includes(f)) : current.enabled_formats.filter((f) => f !== format),
    }));

  return (
    <form onSubmit={submit} className="space-y-4" aria-label="Export settings">
      <fieldset className="space-y-2" disabled={!canManage}>
        <legend className="text-sm font-medium text-fg">Formats people can create</legend>
        <div className="flex flex-wrap gap-4">
          {ALL_FORMATS.map((format) => (
            <Checkbox
              key={format}
              label={FORMAT_LABEL[format]}
              checked={values.enabled_formats.includes(format)}
              onChange={(event) => toggleFormat(format, event.target.checked)}
            />
          ))}
        </div>
      </fieldset>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {NUMBER_FIELDS.map((field) => (
          <TextField
            key={field.key}
            label={field.label}
            hint={field.hint}
            type="number"
            inputMode="numeric"
            min={field.min}
            max={field.max}
            required
            disabled={!canManage}
            value={String(values[field.key])}
            onChange={(event) => setValues((current) => ({ ...current, [field.key]: Number(event.target.value) }))}
          />
        ))}
      </div>
      <p className="text-xs text-fg-muted">
        Set by the environment: at most {config.max_active_per_user} exports in progress per person, {config.rate_limit_per_user} new exports per
        person per hour.{config.customized ? " These settings differ from the installation defaults." : ""}
      </p>
      {update.isError && <Alert tone="error">{errorMessage(update.error, "The settings could not be saved.")}</Alert>}
      {cleanup.isError && <Alert tone="error">{errorMessage(cleanup.error, "Cleanup could not run.")}</Alert>}
      {cleanup.data && (
        <Alert tone="success">
          Cleanup finished: {cleanup.data.expired} expired, {cleanup.data.files_deleted} files deleted, {cleanup.data.failed_interrupted} interrupted exports ended.
        </Alert>
      )}
      {canManage && (
        <div className="flex flex-wrap gap-2">
          <Button type="submit" loading={update.isPending}>
            Save settings
          </Button>
          <Button type="button" variant="secondary" onClick={() => setValues(config.defaults)}>
            Use defaults
          </Button>
          <Button type="button" variant="ghost" loading={cleanup.isPending} onClick={() => cleanup.mutate()}>
            <Trash2 aria-hidden="true" className="h-4 w-4" /> Clean up expired files now
          </Button>
        </div>
      )}
    </form>
  );
}

export function ExportSettings({ canManage }: { canManage: boolean }) {
  const config = useExportConfig();
  return (
    <Card
      title="Export settings"
      description="Limits and retention for every export. The server enforces them; people never see files after they expire."
      actions={config.data?.customized ? <Badge tone="accent">Customized</Badge> : undefined}
    >
      {config.isPending && <p className="text-sm text-fg-muted">Loading settings…</p>}
      {config.isError && <Alert tone="error">{errorMessage(config.error, "Export settings could not be loaded.")}</Alert>}
      {config.data && <ExportSettingsForm key={JSON.stringify(config.data.values)} config={config.data} canManage={canManage} />}
    </Card>
  );
}

