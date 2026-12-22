import { daysLeft, fmtDate, fmtMoney } from "../format";
import Icon from "./Icon";

export function Deadline({ iso }: { iso: string | null }) {
  const d = daysLeft(iso);
  if (d === null) return <span className="chip"><Icon name="clock" size={14} />Sans date limite</span>;
  const today = d >= 0 && fmtDate(iso) === fmtDate(new Date().toISOString());
  const tone = d < 0 ? "chip-off" : d <= 7 ? "chip-hot" : d <= 21 ? "chip-warm" : "chip-cool";
  return (
    <span className={`chip ${tone}`} title={`Date limite : ${fmtDate(iso)}`}>
      <Icon name="clock" size={14} />
      {d < 0 ? `Clos le ${fmtDate(iso)}` : today ? "Aujourd'hui" : `${d} jour${d > 1 ? "s" : ""} · ${fmtDate(iso)}`}
    </span>
  );
}

export default function ProcedureMeta({ item }: {
  item: { deadline_at: string | null; estimated_value: string | null; departments: string[] };
}) {
  const money = fmtMoney(item.estimated_value);
  return (
    <div className="chips">
      <Deadline iso={item.deadline_at} />
      {money !== "—" && <span className="chip"><Icon name="euro" size={14} />{money}</span>}
      {item.departments.length > 0 && (
        <span className="chip"><Icon name="pin" size={14} />{item.departments.slice(0, 4).join(", ")}{item.departments.length > 4 && "…"}</span>
      )}
    </div>
  );
}
