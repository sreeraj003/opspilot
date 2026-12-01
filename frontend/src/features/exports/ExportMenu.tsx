import { ChevronDown, Download, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { DropdownMenu, type DropdownMenuItem } from "@/components/ui/DropdownMenu";
import { useToast } from "@/components/ui/toastContext";
import { useCancelExport, useCreateExport, useDownloadExport, useExportJob, useExportOptions } from "@/features/exports/hooks";
import { FORMAT_LABEL, exportErrorMessage, isActive, isOffered } from "@/features/exports/labels";
import type { CreateExportRequest, ExportJob } from "@/types/exports";

/** One entry in an export menu: what to export (ids only) and how it is labelled. */
export interface ExportChoice {
  id: string;
  label: string;
  request: CreateExportRequest;
}

const FINISHED_MESSAGE: Partial<Record<ExportJob["status"], string>> = {
  cancelled: "The export was cancelled.",
  expired: "The export expired before it was downloaded. Create a new one.",
  revoked: "Your permissions changed, so this export is no longer available.",
};

/**
 * An "Export" menu button for one piece of content. Choosing a format asks the server to generate the file from
 * the persisted, re-authorized content; a small export downloads at once, a large one runs in the background with
 * its progress shown here (and in Export history) and downloads when ready.
 */
export function ExportMenu({ choices, label = "Export", note }: { choices: ExportChoice[]; label?: string; note?: string }) {
  const options = useExportOptions();
  const create = useCreateExport();
  const download = useDownloadExport();
  const cancel = useCancelExport();
  const toast = useToast();
  const [activeId, setActiveId] = useState<string | null>(null);
  const job = useExportJob(activeId).data;
  const downloaded = useRef(new Set<string>());

  const deliver = (ready: ExportJob) => {
    if (downloaded.current.has(ready.export_id)) return;
    downloaded.current.add(ready.export_id);
    download.mutate(ready, {
      onSuccess: () => toast.notify({ tone: "success", title: "Export downloaded", description: ready.file_name ?? undefined }),
    });
  };

  // A background export downloads as soon as it is ready.
  useEffect(() => {
    if (job && job.export_id === activeId && job.status === "completed" && job.downloadable) deliver(job);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- deliver is stable in effect (guarded by the ref)
  }, [job, activeId]);

  const available = choices.filter((choice) => isOffered(options.data, choice.request));
  if (available.length === 0) return null;

  const start = (choice: ExportChoice) => {
    create.reset();
    download.reset();
    cancel.reset();
    setActiveId(null);
    create.mutate(choice.request, {
      onSuccess: (created) => {
        if (created.status === "completed") deliver(created);
        else setActiveId(created.export_id);
      },
    });
  };

  const items: DropdownMenuItem[] = available.map((choice) => ({
    id: choice.id,
    label: choice.label,
    onSelect: () => start(choice),
    disabled: create.isPending,
  }));
  if (note) items.push({ type: "separator", id: "note-separator" }, { type: "label", id: "note", label: note });

  const current = job && job.export_id === activeId ? job : null;
  const working = create.isPending || download.isPending || (current !== null && isActive(current.status));
  const failure =
    (create.error ?? download.error)
      ? exportErrorMessage(create.error ?? download.error)
      : current?.status === "failed"
        ? (current.error?.message ?? "The export could not be generated.")
        : current
          ? FINISHED_MESSAGE[current.status]
          : undefined;

  return (
    <div className="space-y-2">
      <DropdownMenu
        label={label}
        align="start"
        items={items}
        trigger={(props) => (
          <Button {...props} size="sm" variant="secondary" loading={create.isPending || download.isPending}>
            {!(create.isPending || download.isPending) && <Download aria-hidden="true" className="h-4 w-4" />}
            {label}
            <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
          </Button>
        )}
      />
      {current && isActive(current.status) && (
        <div className="flex flex-wrap items-center gap-2 text-sm text-fg-secondary" role="status" aria-live="polite">
          <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" />
          <span>
            {current.status === "pending" ? "Queued" : "Generating"} your {FORMAT_LABEL[current.format]} export. It downloads here when ready, or
            later from <Link className="text-accent-text underline" to="/admin/exports">Export history</Link>.
          </span>
          {current.cancellable && (
            <Button size="sm" variant="ghost" loading={cancel.isPending} onClick={() => cancel.mutate(current.export_id)}>
              Cancel
            </Button>
          )}
        </div>
      )}
      {!working && failure && (
        <Alert tone={current?.status === "cancelled" ? "info" : "error"}>
          {failure}
        </Alert>
      )}
      {cancel.isError && <Alert tone="error">{exportErrorMessage(cancel.error, "The export could not be cancelled.")}</Alert>}
    </div>
  );
}
