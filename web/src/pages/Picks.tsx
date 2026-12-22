import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, Pick, PicksResult } from "../api";
import Icon from "../components/Icon";
import ProcedureMeta from "../components/ProcedureMeta";
import Score from "../components/Score";
import StatusSelect from "../components/StatusSelect";
import { fmtDate, safeUrl } from "../format";
import { Skeleton } from "./Explore";

export default function PicksPage() {
  const [data, setData] = useState<PicksResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    document.title = "Sélection du jour — Tracking Market";
    api<PicksResult>("/api/picks").then(setData).catch((e) => setError(e.message));
  }, []);

  const patch = (id: number, change: Partial<Pick>) =>
    setData((d) => d && { ...d, picks: d.picks.map((p) => (p.id === id ? { ...p, ...change } : p)) });
  /** Shows the change at once, and puts the old value back if the server refuses it. */
  const apply = async (p: Pick, change: Partial<Pick>, path: string, method: string, body?: unknown) => {
    patch(p.id, change);
    try {
      await api(path, { method, body });
    } catch (e) {
      patch(p.id, { team_status: p.team_status, favorite: p.favorite });
      setError((e as Error).message);
    }
  };

  const day = data?.day && new Date(`${data.day}T12:00:00`).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });

  return (
    <>
      <div className="page-head">
        <h1>La sélection <em>du jour</em></h1>
        <p>
          {day && <>{data.is_today ? "Aujourd'hui, " : "Dernière sélection : "}{day}. </>}
          Les marchés que l'agence est le mieux placée pour gagner, choisis par l'IA.
        </p>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      {!data && !error && <Skeleton />}
      {data?.picks.length === 0 && (
        <div className="empty">
          <h2>La première sélection arrive</h2>
          <p>L'IA compare les marchés en cours avec vos projets chaque matin, avant 7 h.</p>
          <Link className="btn primary" to="/">Explorer les marchés</Link>
        </div>
      )}
      <div className="picks">
        {data?.picks.map((p, i) => (
          <article key={p.id} className={`pick ${i === 0 ? "pick-first" : ""}`}>
            <div className="pick-top">
              <span className="pick-rank" aria-label={`Numéro ${i + 1}`}>{i + 1}</span>
              <Score value={p.score} large />
            </div>
            <div className="buyer"><Icon name="building" size={15} />{p.buyer ?? "Acheteur non précisé"}</div>
            <h2><Link to={`/procedures/${p.id}`}>{p.title ?? "Sans titre"}</Link></h2>
            <ProcedureMeta item={p} />
            <p className="pick-why">{p.why}</p>
            <div className="pick-lists">
              {p.strengths.length > 0 && (
                <div><h3>Vos atouts</h3><ul className="pros">{p.strengths.map((s) => <li key={s}><Icon name="check" size={16} />{s}</li>)}</ul></div>
              )}
              {p.watch.length > 0 && (
                <div><h3>À surveiller</h3><ul className="cons">{p.watch.map((s) => <li key={s}><Icon name="alert" size={16} />{s}</li>)}</ul></div>
              )}
              {p.evidence.length > 0 && (
                <div><h3>Références proches</h3>
                  <ul>{p.evidence.map((e) => (
                    <li key={e.label}>{safeUrl(e.url) ? <a href={safeUrl(e.url)!} target="_blank" rel="noreferrer noopener">{e.label}</a> : e.label}</li>
                  ))}</ul>
                </div>
              )}
            </div>
            <div className="pick-actions">
              <Link className="btn primary" to={`/procedures/${p.id}`}>Voir le marché</Link>
              <span className="spacer" />
              <StatusSelect value={p.team_status} onChange={(s) => void apply(p, { team_status: s }, `/api/procedures/${p.id}/state`, "PUT", { status: s })} />
              <button className={`icon ${p.favorite ? "on" : ""}`} aria-pressed={p.favorite} aria-label="Favori" title="Favori"
                      onClick={() => void apply(p, { favorite: !p.favorite }, `/api/procedures/${p.id}/favorite`, p.favorite ? "DELETE" : "PUT")}>
                <Icon name="star" fill={p.favorite} />
              </button>
            </div>
          </article>
        ))}
      </div>
      {data && data.previous.length > 0 && (
        <section className="previous">
          <h2>Sélections précédentes, encore ouvertes</h2>
          <div className="cards">
            {data.previous.map((p) => (
              <article className="card-row" key={p.id}>
                <Score value={p.score} />
                <div className="card-main">
                  <div className="buyer">{p.buyer ?? "Acheteur non précisé"}</div>
                  <h3><Link to={`/procedures/${p.id}`}>{p.title ?? "Sans titre"}</Link></h3>
                  <div className="row"><ProcedureMeta item={p} /><span className="small faint">Choisi le {fmtDate(`${p.day}T12:00:00`)}</span></div>
                </div>
              </article>
            ))}
          </div>
        </section>
      )}
      {data && (
        <p className="tip">
          L'IA s'appuie sur {data.knowledge.projects} projets du site de l'agence et {data.knowledge.contracts} marchés
          gagnés, d'après les données publiques. Le pourcentage est une estimation d'adéquation, pas une probabilité de gagner.
        </p>
      )}
    </>
  );
}
