import { useEffect, useState } from "react";
import { api } from "../api";
import { fmtDate, fmtDateTime } from "../format";

interface Connector {
  connector: string;
  last_run: null | { status: string; mode: string; started_at: string; ended_at: string | null; items_fetched: number; items_new: number; items_failed: number; error: string | null };
  last_success_at: string | null;
  last_24h: number;
  average_7d: number | null;
  series: { day: string; fetched: number; new: number; failed: number; runs: number; failed_runs: number }[];
  alerts: { kind: string; message: string }[];
}
interface Dash {
  connectors: Connector[];
  totals: Record<string, number>;
  parse_rate: { source: string; documents: number; errors: number; parse_rate_pct: string }[];
  coverage: { combo: string; procedures: number }[];
  boamp_joue_on_ted: { boamp_joue_notices: number; found_on_ted: number; pct: string | null }[];
  scope_audit_30d: { reason: string; n: number }[];
  llm_usage_30d: { day: string; calls: number; cost_usd: string }[];
  digests_14d: { day: string; status: string; n: number }[];
}

const NAMES: Record<string, string> = { boamp: "BOAMP", ted: "TED (JOUE)", decp: "DECP" };
const RUN_STATUS: Record<string, string> = { success: "OK", partial: "partiel", failed: "échec", interrupted: "interrompu", running: "en cours" };
const REASONS: Record<string, string> = {
  retenu: "retenus (services)",
  nature_works: "exclus : travaux",
  nature_supplies: "exclus : fournitures",
  nature_supplies_works: "exclus : fournitures et travaux",
  nature_supplies_with_additional_services: "exclus : fournitures + services secondaires",
  cpv_out_of_range: "exclus : CPV hors services",
};
const COMBOS: Record<string, string> = { "boamp + ted": "BOAMP et TED", boamp: "BOAMP seul", ted: "TED seul" };

export default function DashboardPage() {
  const [d, setD] = useState<Dash | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    document.title = "Tableau de bord — Tracking Market";
    api<Dash>("/api/dashboard").then(setD).catch((e) => setError(e.message));
  }, []);
  if (error) return <div className="error">{error}</div>;
  if (!d) return <p className="muted">Chargement…</p>;

  const alerts = d.connectors.flatMap((c) => c.alerts.map((a) => `${NAMES[c.connector]} : ${a.message}`));
  const cost30 = d.llm_usage_30d.reduce((s, r) => s + Number(r.cost_usd), 0);
  const calls30 = d.llm_usage_30d.reduce((s, r) => s + Number(r.calls), 0);
  const overlap = d.boamp_joue_on_ted[0];

  return (
    <>
      <div className="page-head"><h1>Santé des <em>sources</em></h1><p>Ce que l'outil collecte, ce qu'il écarte et ce que coûte l'IA.</p></div>
      {alerts.length > 0 ? (
        <div className="notice-box" style={{ marginBottom: 12 }}>
          <b>À vérifier :</b>
          <ul style={{ margin: "4px 0 0 18px", padding: 0 }}>{alerts.map((a) => <li key={a}>{a}</li>)}</ul>
        </div>
      ) : (
        <div className="ok-box">✓ Tous les connecteurs fonctionnent normalement.</div>
      )}

      <div className="panel">
        <h2 style={{ marginTop: 0 }}>Connecteurs (14 derniers jours)</h2>
        <div className="scroll-x"><table className="simple">
          <thead>
            <tr><th>Source</th><th>Dernière exécution</th><th>Dernier succès</th><th>24 h</th><th>Moyenne 7 j</th><th>Volume par jour</th></tr>
          </thead>
          <tbody>
            {d.connectors.map((c) => {
              const max = Math.max(1, ...c.series.map((s) => s.fetched));
              return (
                <tr key={c.connector}>
                  <td><b>{NAMES[c.connector] ?? c.connector}</b></td>
                  <td className="small">
                    {c.last_run ? <>{RUN_STATUS[c.last_run.status] ?? c.last_run.status} · {fmtDateTime(c.last_run.started_at)}
                      <div className="faint">{c.last_run.items_fetched} lus, {c.last_run.items_new} nouveaux, {c.last_run.items_failed} en erreur</div></> : "jamais"}
                  </td>
                  <td className="small">{fmtDateTime(c.last_success_at)}</td>
                  <td>{c.last_24h}</td>
                  <td>{c.average_7d === null ? "—" : Math.round(c.average_7d)}</td>
                  <td>
                    <div className="bars" title="éléments lus par jour">
                      {c.series.map((s) => (
                        <div key={s.day} className={s.failed_runs ? "fail" : ""}
                             style={{ height: `${Math.max(2, (s.fetched / max) * 32)}px` }}
                             title={`${fmtDate(s.day)} : ${s.fetched} lus${s.failed_runs ? ", échec" : ""}`} />
                      ))}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
        <h3>Taux de parsing</h3>
        {d.parse_rate.map((r) => (
          <div key={r.source} className="small">{NAMES[r.source] ?? r.source} : {r.parse_rate_pct} % ({r.documents.toLocaleString("fr-FR")} documents, {r.errors} en erreur)</div>
        ))}
      </div>

      <div className="grid2" style={{ marginTop: 12 }}>
        <div className="panel">
          <h2 style={{ marginTop: 0 }}>Couverture</h2>
          <dl className="facts">
            <dt>Procédures ouvertes</dt><dd>{d.totals.procedures_open?.toLocaleString("fr-FR")}</dd>
            <dt>Procédures au total</dt><dd>{d.totals.procedures_total?.toLocaleString("fr-FR")}</dd>
            <dt>Résultats (7 jours)</dt><dd>{d.totals.matches_7d}</dd>
            <dt>Doublons à vérifier</dt><dd>{d.totals.review_pending}</dd>
          </dl>
          <h3>Procédures par source</h3>
          {d.coverage.map((c) => (
            <div key={c.combo} className="small">{COMBOS[c.combo] ?? c.combo} : {c.procedures.toLocaleString("fr-FR")}</div>
          ))}
          {overlap && overlap.boamp_joue_notices > 0 && (
            <div className="small muted" style={{ marginTop: 6 }}>
              Avis européens du BOAMP retrouvés sur TED : {overlap.pct} % ({overlap.found_on_ted}/{overlap.boamp_joue_notices})
            </div>
          )}
          <h3>Filtre « services » (30 jours)</h3>
          {d.scope_audit_30d.map((r) => (
            <div key={r.reason} className="small">{REASONS[r.reason] ?? r.reason} : {r.n.toLocaleString("fr-FR")}</div>
          ))}
        </div>
        <div className="panel">
          <h2 style={{ marginTop: 0 }}>IA et digests</h2>
          <dl className="facts">
            <dt>Qualifications (30 j)</dt><dd>{calls30}</dd>
            <dt>Coût IA (30 j)</dt><dd>{cost30.toLocaleString("fr-FR", { style: "currency", currency: "USD" })}</dd>
          </dl>
          <h3>Digests envoyés (14 jours)</h3>
          {d.digests_14d.length === 0 && <div className="small muted">Aucun envoi pour l'instant.</div>}
          {d.digests_14d.map((r) => (
            <div key={r.day + r.status} className="small" style={r.status === "failed" ? { color: "var(--danger)" } : undefined}>
              {fmtDate(r.day)} : {r.n} {r.status === "sent" ? "envoyé(s)" : "en échec"}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
