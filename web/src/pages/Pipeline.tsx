import { DragEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { daysLeft, fmtDeadline, fmtMoney, TEAM_STATUS_LABEL } from "../format";

interface Card {
  id: number;
  title: string;
  buyer: string | null;
  deadline_at: string | null;
  estimated_value: string | null;
  assignee: string | null;
  assigned_to: number | null;
}

const COLUMNS = ["to_study", "go", "no_go", "answered", "won", "lost"];

export default function PipelinePage() {
  const [columns, setColumns] = useState<Record<string, Card[]> | null>(null);
  const [over, setOver] = useState<string | null>(null);

  const load = () => api<{ columns: Record<string, Card[]> }>("/api/pipeline").then((r) => setColumns(r.columns));
  useEffect(() => {
    void load();
  }, []);

  const move = async (card: Card, from: string, to: string) => {
    if (!columns || from === to) return;
    setColumns({
      ...columns,
      [from]: columns[from].filter((c) => c.id !== card.id),
      [to]: [card, ...columns[to]],
    });
    await api(`/api/procedures/${card.id}/state`, { method: "PUT", body: { status: to, assigned_to: card.assigned_to } });
  };

  const onDrop = (e: DragEvent, to: string) => {
    e.preventDefault();
    setOver(null);
    const data = JSON.parse(e.dataTransfer.getData("application/json")) as { card: Card; from: string };
    void move(data.card, data.from, to);
  };

  if (!columns) return <p className="muted">Chargement…</p>;
  const empty = COLUMNS.every((c) => !columns[c]?.length);

  return (
    <>
      <div className="row" style={{ marginBottom: 10 }}>
        <h1 style={{ margin: 0 }}>Pipeline</h1>
        <span className="muted small">Glissez une carte pour changer son statut. Les statuts se posent aussi depuis le fil ou la fiche.</span>
      </div>
      {empty && <div className="panel muted">Aucune procédure suivie pour l'instant : passez un avis en « À étudier » ou « Go » depuis le fil.</div>}
      <div className="kanban">
        {COLUMNS.map((col) => (
          <div key={col} className={`column ${over === col ? "drop" : ""}`}
               onDragOver={(e) => { e.preventDefault(); setOver(col); }}
               onDragLeave={() => setOver(null)} onDrop={(e) => onDrop(e, col)}>
            <h3><span>{TEAM_STATUS_LABEL[col]}</span><span className="badge">{columns[col]?.length ?? 0}</span></h3>
            {(columns[col] ?? []).map((card) => {
              const d = daysLeft(card.deadline_at);
              return (
                <div key={card.id} className="card" draggable
                     onDragStart={(e) => e.dataTransfer.setData("application/json", JSON.stringify({ card, from: col }))}>
                  <Link to={`/procedures/${card.id}`}>{card.title}</Link>
                  <div className="small muted">{card.buyer ?? "—"}</div>
                  <div className="small" style={d !== null && d >= 0 && d <= 7 ? { color: "var(--danger)" } : undefined}>
                    {fmtDeadline(card.deadline_at)} · {fmtMoney(card.estimated_value)}
                  </div>
                  {card.assignee && <div className="small">👤 {card.assignee}</div>}
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </>
  );
}
