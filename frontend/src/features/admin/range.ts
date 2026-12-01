import { useState } from "react";

import type { UsageRange } from "@/types/admin";

/** Date ranges offered by the audit and usage pages. The server bounds every range again (366 days at most). */
export const RANGE_PRESETS = [
  { id: "24h", label: "Last 24 hours", hours: 24 },
  { id: "7d", label: "Last 7 days", hours: 24 * 7 },
  { id: "30d", label: "Last 30 days", hours: 24 * 30 },
  { id: "90d", label: "Last 90 days", hours: 24 * 90 },
  { id: "365d", label: "Last 365 days", hours: 24 * 365 },
] as const;

export type RangePreset = (typeof RANGE_PRESETS)[number]["id"];

/** A preset as an absolute range starting on a whole minute, so the query key stays stable between renders. */
export function presetRange(preset: RangePreset, now = new Date()): UsageRange {
  const hours = RANGE_PRESETS.find((item) => item.id === preset)!.hours;
  const start = new Date(now.getTime() - hours * 3_600_000);
  start.setSeconds(0, 0);
  return { date_from: start.toISOString() };
}

export function useRange(initial: RangePreset = "7d") {
  const [state, setState] = useState(() => ({ preset: initial, range: presetRange(initial) }));
  return { ...state, setPreset: (preset: RangePreset) => setState({ preset, range: presetRange(preset) }) };
}
