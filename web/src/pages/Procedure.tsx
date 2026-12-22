import { FormEvent, useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ProcedureDetail } from "../api";
import Icon from "../components/Icon";
import ProcedureMeta from "../components/ProcedureMeta";
import StatusSelect from "../components/StatusSelect";
import {
  fmtDate,
  fmtDateTime,
  fmtDeadline,
  fmtMoney,
  NOTICE_TYPE_LABEL,
  PROCEDURE_STATUS_LABEL,
  PROCEDURE_TYPE_LABEL,
  RELATION_LABEL,
  safeUrl,
  scoreClass,
} from "../format";

interface UserBrief { id: number; name: string }

export default function ProcedurePage() {
  const { procedureId } = useParams();
  const [p, setP] = useState<ProcedureDetail | null>(null);
  const [users, setUsers] = useState<UserBrief[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [rated, setRated] = useState<Record<number, boolean>>({});
  const navigate = useNavigate();

  const load = useCallback(() => {
    setError(null);
    api<ProcedureDetail>(`/api/procedures/${procedureId}`).then(setP).catch((e) => setError(e.message));
  }, [procedureId]);
  useEffect(load, [load]);
  useEffect(() => {
    api<UserBrief[]>("/api/users").then(setUsers);
  }, []);
  useEffect(() => {
    if (p) void api(`/api/procedures/${p.id}/read`, { method: "PUT", body: { read: true } });
    if (p) document.title = `${p.title} — Tracking Market`;
  }, [p]);

  if (error) return <div className="error">{error}</div>;
  if (!p) return <p className="muted">Chargement…</p>;

  const setState = async (status: string, assigned_to: number | null) => {
    setP({ ...p, state: { ...p.state, status, assigned_to } });
    await api(`/api/procedures/${p.id}/state`, { method: "PUT", body: { status, assigned_to } });
  };
  const toggleFavorite = async () => {
    setP({ ...p, favorite: !p.favorite });
    await api(`/api/procedures/${p.id}/favorite`, { method: p.favorite ? "DELETE" : "PUT" });
  };
  const feedback = async (searchId: number, relevant: boolean) => {
    await api(`/api/searches/${searchId}/matches/${p.id}/feedback`, { method: "PUT", body: { relevant } });
    setRated((r) => ({ ...r, [searchId]: relevant }));
  };

  return (
    <>
      <button className="back" onClick={() => (window.history.state?.idx > 0 ? navigate(-1) : navigate("/"))}><Icon name="back" />Retour</button>
      <div className="panel proc-head">
        <div className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="buyer"><Icon name="building" size={15} />{p.buyer?.name ?? "Acheteur non précisé"}</div>
            <h1>{p.title}</h1>
            <div className="row">
              <span className="chip chip-state">{PROCEDURE_STATUS_LABEL[p.status] ?? p.status}</span>
              <ProcedureMeta item={p} />
            </div>
          </div>
          <button className={`icon ${p.favorite ? "on" : ""}`} onClick={toggleFavorite} title="Favori" aria-label="Favori" aria-pressed={p.favorite}>
            <Icon name="star" size={24} fill={p.favorite} />
          </button>
        </div>
        <div className="row proc-actions">
          <label style={{ margin: 0 }}>Statut</label>
          <StatusSelect value={p.state.status} onChange={(s) => setState(s, p.state.assigned_to)} />
          <label style={{ margin: 0 }}>Assigné à</label>
          <select value={p.state.assigned_to ?? ""}
                  onChange={(e) => setState(p.state.status, e.target.value ? Number(e.target.value) : null)}>
            <option value="">—</option>
            {users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
          </select>
          <span className="spacer" />
          {safeUrl(p.url) && <a className="btn primary" href={safeUrl(p.url)!} target="_blank" rel="noreferrer noopener">Avis d'origine <Icon name="external" size={15} /></a>}
          {safeUrl(p.buyer_profile_url) && (
            <a className="btn" href={safeUrl(p.buyer_profile_url)!} target="_blank" rel="noreferrer noopener">Profil acheteur (DCE) <Icon name="external" size={15} /></a>
          )}
        </div>
      </div>

      <div className="grid2" style={{ marginTop: 12 }}>
        <div>
          {p.matches.length > 0 && (
            <div className="panel">
              <h2 style={{ marginTop: 0 }}><Icon name="spark" /> Analyse IA</h2>
              {p.matches.map((m) => (
                <div className="ai" key={m.search_id}>
                  <div className="row">
                    <span className={scoreClass(m.score)}>{m.score ?? "—"}</span>
                    <strong>{m.search_name}</strong>
                    <span className="spacer" />
                    {m.search_id in rated && <span className="small muted">Merci, c'est noté.</span>}
                    <button className={`icon ${rated[m.search_id] === true ? "yes" : ""}`} title="Pertinent" aria-label="Pertinent" onClick={() => feedback(m.search_id, true)}><Icon name="up" /></button>
                    <button className={`icon ${rated[m.search_id] === false ? "no" : ""}`} title="Non pertinent" aria-label="Non pertinent" onClick={() => feedback(m.search_id, false)}><Icon name="down" /></button>
                  </div>
                  {m.summary ? <div className="pre" style={{ marginTop: 4 }}>{m.summary}</div>
                    : <div className="small faint">Pas encore de score IA pour cet avis.</div>}
                  {m.why && <div style={{ marginTop: 4 }}><b>Pourquoi :</b> {m.why}</div>}
                  {m.red_flags.length > 0 && <div className="flags" style={{ marginTop: 4 }}><Icon name="alert" size={14} /> {m.red_flags.join(" · ")}</div>}
                </div>
              ))}
              <div className="small faint">Résumés générés par IA : vérifiez toujours dans l'avis d'origine.</div>
            </div>
          )}

          <div className="panel">
            <h2 style={{ marginTop: 0 }}>Description</h2>
            <div className="pre">{p.description ?? <span className="muted">Non précisée.</span>}</div>
          </div>

          {p.lots.length > 0 && (
            <div className="panel">
              <h2 style={{ marginTop: 0 }}>Lots ({p.lots.length})</h2>
              <table className="simple">
                <thead><tr><th>Lot</th><th>Intitulé</th><th>Nature</th><th>Montant</th></tr></thead>
                <tbody>
                  {p.lots.map((l) => (
                    <tr key={l.lot_key}>
                      <td className="nowrap">{l.lot_key}</td>
                      <td>{l.title ?? "—"}{l.description && <div className="small muted">{l.description.slice(0, 300)}</div>}</td>
                      <td className="small">{l.nature ?? "—"}</td>
                      <td className="nowrap small">{fmtMoney(l.estimated_value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="panel">
            <h2 style={{ marginTop: 0 }}>Historique des avis ({p.notices.length})</h2>
            <ul className="timeline">
              {p.notices.map((n) => (
                <li key={n.id}>
                  <div className="row">
                    <strong>{NOTICE_TYPE_LABEL[n.notice_type] ?? n.notice_type}</strong>
                    <span className="tag">{n.source_label}</span>
                    <span className="muted small">publié le {fmtDate(n.published_at)}</span>
                    <span className="spacer" />
                    {safeUrl(n.url) && <a className="small" href={safeUrl(n.url)!} target="_blank" rel="noreferrer noopener">{n.source_notice_id} ↗</a>}
                  </div>
                  {n.deadline_at && <div className="small">Date limite : {fmtDateTime(n.deadline_at)}</div>}
                  {n.changes.length > 0 && <div className="small pre" style={{ marginTop: 2 }}>{n.changes.join("\n")}</div>}
                  {n.award_outcome && (
                    <div className="small muted">Résultat : {n.award_outcome === "awarded" ? "attribué" : n.award_outcome === "unsuccessful" ? "infructueux" : n.award_outcome}</div>
                  )}
                </li>
              ))}
            </ul>
          </div>

          {p.awards.length > 0 && (
            <div className="panel">
              <h2 style={{ marginTop: 0 }}>Attributaires</h2>
              <table className="simple">
                <thead><tr><th>Titulaire</th><th>Lot</th><th>Montant</th><th>Date</th><th>Source</th></tr></thead>
                <tbody>
                  {p.awards.map((a, i) => (
                    <tr key={i}>
                      <td>{a.supplier_name ?? "—"}{a.supplier_siret && <div className="small faint">{a.supplier_siret}</div>}</td>
                      <td className="small">{a.lot_key ?? "—"}</td>
                      <td className="nowrap">{fmtMoney(a.amount)}</td>
                      <td className="nowrap small">{fmtDate(a.award_date)}</td>
                      <td className="small">{a.source === "decp" ? "DECP" : "avis"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <Comments p={p} onChange={load} />
        </div>

        <div>
          <div className="panel">
            <h2 style={{ marginTop: 0 }}>En bref</h2>
            <dl className="facts">
              <dt>Date limite</dt><dd><b>{fmtDeadline(p.deadline_at)}</b></dd>
              <dt>Montant estimé</dt><dd>{fmtMoney(p.estimated_value)}</dd>
              <dt>Procédure</dt><dd>{p.procedure_type ? PROCEDURE_TYPE_LABEL[p.procedure_type] ?? p.procedure_type : "—"}</dd>
              <dt>Départements</dt><dd>{p.departments.join(", ") || "—"}</dd>
              <dt>1re publication</dt><dd>{fmtDate(p.first_published_at)}</dd>
              <dt>Mise à jour</dt><dd>{fmtDate(p.last_updated_at)}</dd>
            </dl>
            <h3>Codes CPV</h3>
            {p.cpv.slice(0, 8).map((c) => (
              <div key={c.code} className="small"><span className="tag">{c.code}</span>{c.label ?? ""}</div>
            ))}
            <h3>Vu sur</h3>
            {p.sources.map((s) => (
              <div key={s.source} className="small">
                {s.label} · {s.notice_count} avis · depuis le {fmtDate(s.first_published_at)}
              </div>
            ))}
          </div>

          {(p.relations.earlier.length > 0 || p.relations.later.length > 0) && (
            <div className="panel">
              <h2 style={{ marginTop: 0 }}>Consultations liées</h2>
              {p.relations.earlier.map((r) => (
                <div key={r.id} className="small" style={{ marginBottom: 6 }}>
                  {RELATION_LABEL[r.kind] ?? r.kind} de : <Link to={`/procedures/${r.id}`}>{r.title}</Link>
                  <span className="muted"> ({PROCEDURE_STATUS_LABEL[r.status] ?? r.status})</span>
                </div>
              ))}
              {p.relations.later.map((r) => (
                <div key={r.id} className="small" style={{ marginBottom: 6 }}>
                  {r.kind === "renewal" ? "Renouvelée par" : "Relancée par"} : <Link to={`/procedures/${r.id}`}>{r.title}</Link>
                  <span className="muted"> (date limite {fmtDate(r.deadline_at)})</span>
                </div>
              ))}
            </div>
          )}

          {p.buyer && (
            <div className="panel">
              <h2 style={{ marginTop: 0 }}>Acheteur</h2>
              <div><b>{p.buyer.name}</b></div>
              <div className="small muted">
                {[p.buyer.city, p.buyer.department && `(${p.buyer.department})`].filter(Boolean).join(" ")}
                {p.buyer.siret && <> · SIRET {p.buyer.siret}</>}
              </div>
              <div className="small muted">{p.buyer.procedure_count} procédure(s) suivie(s) dans l'outil</div>
              {p.buyer.past_contracts.length > 0 && (
                <>
                  <h3>Marchés attribués (DECP)</h3>
                  <table className="simple">
                    <tbody>
                      {p.buyer.past_contracts.map((c, i) => (
                        <tr key={i}>
                          <td>
                            <div>{c.object ?? "—"}</div>
                            <div className="small muted">
                              {c.supplier_name ?? "?"} · {fmtMoney(c.amount)} · notifié le {fmtDate(c.notified_at)}
                              {c.estimated_end_date && <> · fin estimée {fmtDate(c.estimated_end_date)}</>}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </>
  );
}

function Comments({ p, onChange }: { p: ProcedureDetail; onChange: () => void }) {
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!body.trim()) return;
    setBusy(true);
    try {
      await api(`/api/procedures/${p.id}/comments`, { method: "POST", body: { body } });
      setBody("");
      onChange();
    } finally {
      setBusy(false);
    }
  };
  const remove = async (id: number) => {
    if (!confirm("Supprimer ce commentaire ?")) return;
    await api(`/api/comments/${id}`, { method: "DELETE" });
    onChange();
  };
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>Commentaires ({p.comments.length})</h2>
      {p.comments.map((c) => (
        <div className="comment" key={c.id}>
          <div className="row small">
            <b>{c.author}</b><span className="muted">{fmtDateTime(c.created_at)}</span>
            <span className="spacer" />
            {c.mine && <button className="icon danger small" onClick={() => remove(c.id)} title="Supprimer" aria-label="Supprimer"><Icon name="trash" size={15} /></button>}
          </div>
          <div className="pre">{c.body}</div>
        </div>
      ))}
      <form onSubmit={submit} style={{ marginTop: 8 }}>
        <textarea placeholder="Ajouter un commentaire pour l'équipe…" value={body} onChange={(e) => setBody(e.target.value)} />
        <button className="primary" type="submit" disabled={busy || !body.trim()} style={{ marginTop: 6 }}>Publier</button>
      </form>
    </div>
  );
}
