import { CheckCircle2, KeyRound, RotateCcw, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { FormField } from "@/components/ui/FormField";
import { Input, PasswordInput, Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/Layout";
import { SkeletonText } from "@/components/ui/Skeleton";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { Switch } from "@/components/ui/Switch";
import { Tabs } from "@/components/ui/Tabs";
import { useToast } from "@/components/ui/toastContext";
import {
  useClearProviderKey,
  useInstallationSettings,
  useSetProviderKey,
  useTestAISettings,
  useUpdateSettings,
  useValidateSettings,
} from "@/features/admin/hooks";
import { Row, TestResult } from "@/features/ai/TestResult";
import { ExportSettings } from "@/features/exports/ExportSettings";
import { formatBytes } from "@/features/exports/labels";
import { usePermissions } from "@/features/permissions/permissionsContext";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { ApiError } from "@/services/apiClient";
import type {
  ConnectorConfigurationSummary,
  InstallationSettings,
  JsonValue,
  ProviderCredentialStatus,
  SettingField,
  SettingProblem,
  SettingSection,
  SettingValues,
  SettingsValidationResult,
} from "@/types/admin";
import { errorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";

const TABS = [
  { id: "general", label: "General" },
  { id: "ai", label: "AI provider" },
  { id: "query_limits", label: "Query limits" },
  { id: "retention", label: "Retention" },
  { id: "security", label: "Security" },
  { id: "exports", label: "Exports" },
  { id: "connectors", label: "Connectors" },
] as const;
type TabId = (typeof TABS)[number]["id"];

function display(value: JsonValue, field: SettingField): string {
  if (value === null || value === undefined || value === "") return field.nullable ? "Not set" : "—";
  if (typeof value === "boolean") return value ? "On" : "Off";
  return `${String(value)}${field.unit ? ` ${field.unit}` : ""}`;
}

/** The server answers a refused save with a list of field problems in ``details``. */
function problemsOf(error: unknown): SettingProblem[] {
  if (error instanceof ApiError && Array.isArray(error.details)) {
    return (error.details as unknown[]).filter((item): item is SettingProblem => typeof item === "object" && item !== null && "message" in item);
  }
  return [];
}

function same(a: JsonValue | undefined, b: JsonValue | undefined): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

function hint(field: SettingField): string {
  const parts = [field.description];
  if (field.minimum !== null && field.maximum !== null) parts.push(`Allowed: ${field.minimum} to ${field.maximum}${field.unit ? ` ${field.unit}` : ""}.`);
  if (field.env_ceiling) parts.push("The environment value is the ceiling: settings can only tighten it.");
  if (field.disable_only) parts.push("Can only be turned off here when the environment turns it on.");
  if (field.nullable) parts.push("Leave empty for no limit.");
  return parts.join(" ");
}

function FieldControl({
  field,
  value,
  onChange,
  disabled,
  error,
}: {
  field: SettingField;
  value: JsonValue;
  onChange: (value: JsonValue) => void;
  disabled: boolean;
  error?: string;
}) {
  const label = field.label;
  if (field.kind === "boolean") {
    return (
      <div className="space-y-1">
        <Switch
          label={label}
          description={hint(field)}
          checked={value === true}
          onCheckedChange={onChange}
          disabled={disabled || (field.disable_only && field.environment_value === false && value !== true)}
        />
        {error && <p className="text-xs text-danger-text">{error}</p>}
      </div>
    );
  }
  if (field.kind === "choice") {
    return (
      <FormField label={label} description={hint(field)} error={error}>
        <Select value={value === null ? "" : String(value)} disabled={disabled} onChange={(event) => onChange(event.target.value)}>
          {field.choices.map((choice) => (
            <option key={choice} value={choice}>
              {choice}
            </option>
          ))}
        </Select>
      </FormField>
    );
  }
  const numeric = field.kind === "integer" || field.kind === "number";
  return (
    <FormField label={label} description={hint(field)} error={error}>
      <Input
        type={numeric ? "number" : "text"}
        inputMode={field.kind === "integer" ? "numeric" : field.kind === "number" ? "decimal" : undefined}
        step={field.kind === "number" ? "any" : undefined}
        min={field.minimum ?? undefined}
        max={field.maximum ?? undefined}
        disabled={disabled}
        value={value === null || value === undefined ? "" : String(value)}
        onChange={(event) => {
          const text = event.target.value;
          if (!numeric) onChange(text);
          else if (text.trim() === "") onChange(null);
          else onChange(Number(text));
        }}
      />
    </FormField>
  );
}

function ValidationSummary({ result }: { result: SettingsValidationResult }) {
  if (!result.valid) {
    return (
      <Alert tone="error" title="These values cannot be saved">
        <ul className="list-disc pl-5">
          {result.problems.map((problem, index) => (
            <li key={index}>{problem.message}</li>
          ))}
        </ul>
      </Alert>
    );
  }
  return (
    <Alert tone="success" title="The values are valid">
      {result.changes.length === 0
        ? "Nothing would change."
        : `Saving would change: ${result.changes.map((change) => change.field.replace(/_/g, " ")).join(", ")}.`}
    </Alert>
  );
}

/** One settings section: every field with where its value comes from, validated by the server before saving. */
function SectionForm({ section, canManage, onTest }: { section: SettingSection; canManage: boolean; onTest?: (values: SettingValues) => void }) {
  const [draft, setDraft] = useState<SettingValues>({});
  const validate = useValidateSettings();
  const update = useUpdateSettings();
  const toast = useToast();

  const current = (field: SettingField): JsonValue => (field.key in draft ? draft[field.key]! : field.value);
  const changes: SettingValues = Object.fromEntries(Object.entries(draft).filter(([key, value]) => !same(value, section.fields.find((f) => f.key === key)?.value)));
  const dirty = Object.keys(changes).length > 0;
  const problems = [...problemsOf(update.error), ...(validate.data?.valid === false ? validate.data.problems : [])];
  const fieldError = (key: string) => problems.find((problem) => problem.field === key)?.message;
  const generalProblems = update.isError && problemsOf(update.error).length === 0 ? [errorMessage(update.error, "The settings could not be saved.")] : [];

  const set = (key: string, value: JsonValue) => {
    validate.reset();
    setDraft((previous) => ({ ...previous, [key]: value }));
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    update.mutate(
      { section: section.name, values: changes },
      {
        onSuccess: () => {
          setDraft({});
          validate.reset();
          toast.notify({ tone: "success", title: `${section.title} saved` });
        },
      },
    );
  };
  const reset = (field: SettingField) =>
    update.mutate({ section: section.name, values: { [field.key]: null } }, { onSuccess: () => toast.notify({ tone: "success", title: `${field.label} reset` }) });

  return (
    <Card title={section.title} description={section.description} actions={section.updated_at ? <span className="text-xs text-fg-muted">Updated {formatDateTime(section.updated_at)}</span> : undefined}>
      <form onSubmit={submit} className="space-y-5" aria-label={`${section.title} settings`}>
        <div className="grid gap-5 md:grid-cols-2">
          {section.fields.map((field) => (
            <div key={field.key} className="min-w-0 space-y-1.5" data-setting={field.key}>
              <FieldControl field={field} value={current(field)} onChange={(value) => set(field.key, value)} disabled={!canManage} error={fieldError(field.key)} />
              <div className="flex flex-wrap items-center gap-2 text-xs text-fg-muted">
                {field.overridden ? <Badge tone="accent">Customized</Badge> : <Badge>{field.source === "environment" ? "Environment" : "Default"}</Badge>}
                {field.overridden && <span>Without the setting: {display(field.environment_value, field)}</span>}
                {field.ignored_override && <Badge tone="warning">Saved value ignored (outside the allowed range)</Badge>}
                {canManage && field.overridden && (
                  <button type="button" className="inline-flex items-center gap-1 text-accent-text hover:underline" onClick={() => reset(field)}>
                    <RotateCcw aria-hidden="true" className="h-3 w-3" /> Reset {field.label.toLowerCase()}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
        {section.notes.map((note) => (
          <p key={note} className="text-xs text-fg-muted">
            {note}
          </p>
        ))}
        {validate.data && <ValidationSummary result={validate.data} />}
        {validate.isError && <Alert tone="error">{errorMessage(validate.error, "The values could not be checked.")}</Alert>}
        {problems.length > 0 && problems.some((problem) => !problem.field) && (
          <Alert tone="error">{problems.filter((problem) => !problem.field).map((problem) => problem.message).join(" ")}</Alert>
        )}
        {generalProblems.map((message) => (
          <Alert key={message} tone="error">
            {message}
          </Alert>
        ))}
        {canManage ? (
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={!dirty} loading={update.isPending}>
              Save changes
            </Button>
            <Button type="button" variant="secondary" disabled={!dirty} loading={validate.isPending} onClick={() => validate.mutate({ section: section.name, values: changes })}>
              <CheckCircle2 aria-hidden="true" className="h-4 w-4" /> Validate
            </Button>
            {onTest && (
              <Button type="button" variant="secondary" onClick={() => onTest(changes)}>
                Test {dirty ? "these values" : "saved settings"}
              </Button>
            )}
            {dirty && (
              <Button type="button" variant="ghost" onClick={() => { setDraft({}); validate.reset(); update.reset(); }}>
                Discard changes
              </Button>
            )}
          </div>
        ) : (
          <p className="text-xs text-fg-muted">You can view these settings. Changing them needs the settings management permission.</p>
        )}
      </form>
    </Card>
  );
}

function CredentialRow({ credential, canManage }: { credential: ProviderCredentialStatus; canManage: boolean }) {
  const [key, setKey] = useState("");
  const save = useSetProviderKey();
  const clear = useClearProviderKey();
  const toast = useToast();
  const source =
    credential.source === "database" ? "Entered by an administrator" : credential.source === "environment" ? "From the environment" : "No key configured";
  return (
    <div className="space-y-3 rounded-md border border-line p-4" role="group" aria-label={`${credential.display_name} API key`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-fg">{credential.display_name}</p>
        <StatusIndicator tone={credential.source ? "success" : "neutral"} label={source} />
      </div>
      <dl className="space-y-1 text-sm">
        <Row label="Stored key">{credential.database_key_configured ? (credential.database_key_readable ? "Stored (encrypted)" : "Stored, but cannot be decrypted") : "None"}</Row>
        <Row label="Environment key">{credential.environment_key_configured ? "Configured" : "None"}</Row>
        {credential.updated_at && <Row label="Changed">{formatDateTime(credential.updated_at)}</Row>}
      </dl>
      {canManage && (
        <form
          className="flex flex-col gap-2 sm:flex-row sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate(
              { provider: credential.provider, apiKey: key.trim() },
              { onSuccess: () => { setKey(""); toast.notify({ tone: "success", title: `${credential.display_name} key saved` }); } },
            );
          }}
        >
          <FormField label="New API key" description="Write-only: the key is encrypted and never shown again." className="flex-1">
            <PasswordInput revealLabel="API key" autoComplete="off" value={key} onChange={(event) => setKey(event.target.value)} />
          </FormField>
          <Button type="submit" disabled={key.trim() === ""} loading={save.isPending}>
            <KeyRound aria-hidden="true" className="h-4 w-4" /> Save key
          </Button>
          {credential.database_key_configured && (
            <Button type="button" variant="ghost" loading={clear.isPending} onClick={() => clear.mutate(credential.provider, { onSuccess: () => toast.notify({ tone: "success", title: "Stored key removed" }) })}>
              <Trash2 aria-hidden="true" className="h-4 w-4" /> Remove stored key
            </Button>
          )}
        </form>
      )}
      {save.isError && <Alert tone="error">{errorMessage(save.error, "The key could not be saved.")}</Alert>}
      {clear.isError && <Alert tone="error">{errorMessage(clear.error, "The key could not be removed.")}</Alert>}
    </div>
  );
}

function AISettings({ data }: { data: InstallationSettings }) {
  const section = data.sections.find((entry) => entry.name === "ai");
  const test = useTestAISettings();
  return (
    <div className="space-y-6">
      {section && <SectionForm section={section} canManage={data.can_manage} onTest={(values) => test.mutate(values)} />}
      {(test.isPending || test.data || test.isError) && (
        <Card title="Configuration test" description="One short request to the provider with the values shown. Nothing is saved.">
          {test.isPending && <p className="text-sm text-fg-muted">Testing…</p>}
          {test.isError && <Alert tone="error">{errorMessage(test.error, "The test could not run.")}</Alert>}
          {test.data && !test.isPending && <TestResult result={test.data} />}
        </Card>
      )}
      <Card title="Providers" description="Which providers have what they need. The provider in use is chosen above.">
        <ul className="divide-y divide-line">
          {data.providers.map((provider) => (
            <li key={provider.name} className="flex flex-col gap-1 py-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <p className="text-sm font-medium text-fg">
                  {provider.display_name} {provider.is_active && <Badge tone="accent">In use</Badge>}
                </p>
                <p className="text-xs break-all text-fg-muted">
                  {provider.model ?? "No model"}
                  {provider.base_url ? ` · ${provider.base_url}` : ""}
                </p>
              </div>
              <StatusIndicator
                tone={provider.configured ? "success" : "warning"}
                label={provider.configured ? "Configured" : `Missing: ${provider.missing_settings.join(", ")}`}
              />
            </li>
          ))}
        </ul>
      </Card>
      <Card title="API keys" description="Keys are encrypted with the installation's encryption key. They are never returned, logged or audited.">
        {!data.encryption_configured && (
          <Alert tone="warning" className="mb-4">
            Keys cannot be stored until CONNECTOR_ENCRYPTION_KEY is set in the environment.
          </Alert>
        )}
        <div className="grid gap-4 lg:grid-cols-2">
          {data.credentials.map((credential) => (
            <CredentialRow key={credential.provider} credential={credential} canManage={data.can_manage && data.encryption_configured} />
          ))}
        </div>
      </Card>
    </div>
  );
}

function ConnectorSummary({ summary }: { summary: ConnectorConfigurationSummary }) {
  return (
    <Card
      title="Connector configuration"
      description="A summary of the company API connectors. Connectors are created and changed on the Connectors page; network rules come from the environment."
      actions={
        <Link to="/admin/connectors" className="text-sm text-accent-text hover:underline">
          Open connectors
        </Link>
      }
    >
      <dl className="grid gap-x-8 gap-y-2 text-sm md:grid-cols-2">
        <Row label="Connectors">{`${summary.total} (${summary.active} active, ${summary.inactive} inactive)`}</Row>
        <Row label="Last test">{`${summary.test_passed} passed, ${summary.test_failed} failed, ${summary.untested} untested`}</Row>
        <Row label="Credential encryption">{summary.encryption_configured ? "Configured" : "Not configured"}</Row>
        <Row label="Allowed hosts">{summary.allowed_hosts === 0 ? "Any public host" : String(summary.allowed_hosts)}</Row>
        <Row label="Allowed private networks">{String(summary.allowed_private_networks)}</Row>
        <Row label="Plain HTTP">{summary.plain_http_allowed ? "Allowed" : "Refused"}</Row>
        <Row label="Longest timeout">{`${summary.max_timeout_seconds} s`}</Row>
        <Row label="Largest response">{formatBytes(summary.max_response_bytes)}</Row>
      </dl>
    </Card>
  );
}

/** Installation settings: general, AI provider, limits, retention, security, exports and a connector summary. */
export function SettingsPage() {
  useDocumentTitle("Installation settings");
  const settings = useInstallationSettings();
  const { hasPermission } = usePermissions();
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab");
  const tab: TabId = TABS.some((item) => item.id === requested) ? (requested as TabId) : "general";
  const data = settings.data;

  const sectionTab = (name: string) => {
    const section = data?.sections.find((entry) => entry.name === name);
    return section ? <SectionForm key={`${section.name}-${section.updated_at}`} section={section} canManage={data!.can_manage} /> : null;
  };
  const content = (id: TabId) => {
    if (!data) return null;
    if (id === "ai") return <AISettings data={data} />;
    if (id === "exports") return <ExportSettings canManage={hasPermission("settings:manage")} />;
    if (id === "connectors") return <ConnectorSummary summary={data.connectors} />;
    if (id === "retention") {
      return (
        <div className="space-y-4">
          {sectionTab(id)}
          {data.unavailable.map((item) => (
            <Alert key={item.key} tone="info" title={`${item.label}: not applicable`}>
              {item.reason}
            </Alert>
          ))}
        </div>
      );
    }
    return sectionTab(id);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Installation settings"
        description="Settings stored in the database and validated by the server. Environment limits are ceilings: these settings can tighten them but never loosen them."
        meta={data && !data.can_manage ? <Badge>Read only</Badge> : undefined}
      />
      {settings.isPending && <SkeletonText lines={6} />}
      {settings.isError && <Alert tone="error">{errorMessage(settings.error, "Settings could not be loaded.")}</Alert>}
      {data && (
        <Tabs
          label="Settings sections"
          value={tab}
          onValueChange={(id) => setParams({ tab: id }, { replace: true })}
          items={TABS.map((item) => ({ id: item.id, label: item.label, content: content(item.id) }))}
        />
      )}
    </div>
  );
}
