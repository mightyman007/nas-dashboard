import type { PolicyMode } from '../api/types';

interface PolicySelectProps {
  value: PolicyMode | '';
  defaultMode: PolicyMode;
  onChange: (mode: PolicyMode | null) => void;
  disabled?: boolean;
}

export function PolicySelect({ value, defaultMode, onChange, disabled }: PolicySelectProps): React.ReactElement {
  return (
    <select
      className="select"
      value={value || ''}
      disabled={disabled}
      onChange={(event) => {
        const next = event.target.value;
        onChange(next === '' ? null : (next as PolicyMode));
      }}
      aria-label="Update policy"
    >
      <option value="">Default ({defaultMode})</option>
      <option value="auto">Auto</option>
      <option value="notify">Notify</option>
      <option value="pinned">Pinned</option>
      <option value="ignored">Ignored</option>
    </select>
  );
}
