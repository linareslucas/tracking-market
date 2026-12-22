import { TEAM_STATUSES } from "../format";

export default function StatusSelect({
  value,
  onChange,
  compact = false,
}: {
  value: string;
  onChange: (status: string) => void;
  compact?: boolean;
}) {
  return (
    <select
      aria-label="Statut de l'équipe"
      className={`status-pill status-${value}`}
      value={value}
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => onChange(e.target.value)}
      style={compact ? { padding: "1px 4px" } : undefined}
    >
      {TEAM_STATUSES.map(([code, label]) => (
        <option key={code} value={code}>{label}</option>
      ))}
    </select>
  );
}
