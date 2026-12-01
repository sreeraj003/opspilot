/**
 * The categorical chart palette (tokens --color-chart-1..8, with separate light and dark steps). Slots are
 * assigned in a fixed order and never cycled: the server limits a chart to at most eight series or slices, so a
 * colour always belongs to one entity, and filtering never repaints the remaining ones.
 */
export const PALETTE_SIZE = 8;

export function chartColor(slot: number): string {
  const index = Math.min(Math.max(Math.trunc(slot), 0), PALETTE_SIZE - 1);
  return `var(--color-chart-${index + 1})`;
}
