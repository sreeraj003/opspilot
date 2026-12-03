import { Link } from "react-router";

import { cn } from "@/utils/cn";

const STEPS = [
  { id: "permissions", label: "Permissions", hint: "what people can do and which data", to: "/admin/permissions" },
  { id: "roles", label: "Roles", hint: "bundle permissions", to: "/admin/roles" },
  { id: "users", label: "Users", hint: "give people roles", to: "/admin/users" },
] as const;

/** The access setup order (Permissions, then Roles, then Users), shown on each of those pages. */
export function AccessSteps({ current }: { current: (typeof STEPS)[number]["id"] }) {
  return (
    <nav aria-label="Access setup steps">
      <ol className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
        {STEPS.map((step, index) => (
          <li key={step.id} className="flex items-center gap-2">
            {index > 0 && <span aria-hidden="true">→</span>}
            <Link
              to={step.to}
              aria-current={step.id === current ? "step" : undefined}
              className={cn("rounded-xs hover:text-fg", step.id === current && "font-semibold text-fg")}
            >
              {index + 1}. {step.label}
            </Link>
            <span className="hidden sm:inline">({step.hint})</span>
          </li>
        ))}
      </ol>
    </nav>
  );
}
