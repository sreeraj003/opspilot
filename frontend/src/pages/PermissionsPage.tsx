import { KeyRound } from "lucide-react";
import { Link } from "react-router";

import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { PageHeader } from "@/components/ui/Layout";
import { Spinner } from "@/components/ui/Spinner";
import { AccessSteps } from "@/features/rbac/AccessSteps";
import { Card } from "@/features/rbac/components";
import { usePermissionList } from "@/features/rbac/hooks";
import { ADMINISTRATOR_ONLY, groupHint, groupPermissions } from "@/features/rbac/keys";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { errorMessage } from "@/utils/errors";

/** The built-in permissions. There are only a handful, so one request lists them all. */
const BUILT_IN_PERMISSIONS = { offset: 0, limit: 100, status: "all", resource_type: "system" } as const;

export function PermissionsPage() {
  useDocumentTitle("Permissions");
  const list = usePermissionList(BUILT_IN_PERMISSIONS);
  const groups = groupPermissions(list.data?.items ?? []);

  return (
    <div className="space-y-section">
      <PageHeader
        eyebrow={<AccessSteps current="permissions" />}
        title="Permissions"
        description="These are the permissions OpsPilot provides. Each one works on its own and looks after the data it needs, so there is nothing to set up here. Add the ones people need to a role, then give the role to users."
      />

      {list.isPending ? (
        <Spinner label="Loading permissions" />
      ) : list.isError ? (
        <ErrorState
          message={errorMessage(list.error, "Permissions could not be loaded.")}
          onRetry={() => void list.refetch()}
          retrying={list.isFetching}
        />
      ) : groups.length === 0 ? (
        <EmptyState icon={KeyRound} title="No permissions found" description="The built-in permissions are missing. Run the database update, then reload." />
      ) : (
        <div className="grid gap-section lg:grid-cols-2">
          {groups.map(({ group, items }) => (
            <Card key={group} title={group} description={groupHint(group)}>
              <ul className="divide-y divide-border" aria-label={`${group} permissions`}>
                {items.map((permission) => (
                  <li key={permission.id} className="py-3 first:pt-0 last:pb-0">
                    <Link to={`/admin/permissions/${permission.id}`} className="font-medium text-fg hover:underline">
                      {permission.name}
                    </Link>
                    {(permission.administrator_only ?? ADMINISTRATOR_ONLY.has(permission.key)) && (
                      <span className="ml-2 text-xs text-fg-muted">Administrator role only</span>
                    )}
                    {!permission.is_active && <span className="ml-2 text-xs text-fg-muted">Turned off</span>}
                    {permission.description && <p className="mt-0.5 text-sm text-fg-secondary">{permission.description}</p>}
                    <p className="mt-1 text-xs text-fg-muted">
                      {permission.role_count === 1 ? "In 1 role" : `In ${permission.role_count} roles`}
                    </p>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
