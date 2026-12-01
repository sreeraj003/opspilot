import { Select } from "@/components/ui/Input";
import { RANGE_PRESETS, type RangePreset } from "@/features/admin/range";

export function RangeSelect({ value, onChange, className }: { value: RangePreset; onChange: (preset: RangePreset) => void; className?: string }) {
  return (
    <Select aria-label="Date range" value={value} onChange={(event) => onChange(event.target.value as RangePreset)} className={className}>
      {RANGE_PRESETS.map((preset) => (
        <option key={preset.id} value={preset.id}>
          {preset.label}
        </option>
      ))}
    </Select>
  );
}
