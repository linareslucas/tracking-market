import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router-dom";
import { api, FeedItem, SavedSearch } from "../api";
import StatusSelect from "../components/StatusSelect";
import { daysLeft, fmtDeadline, fmtMoney, scoreClass } from "../format";
import { useMe } from "../App";

type Sort = "score" | "deadline" | "published" | "amount";

export default function SearchesPage() {
  const { searchId } = useParams();
  const navigate = useNavigate();
  const [searches, setSearches] = useState<SavedSearch[] | null>(null);

  useEffect(() => {
    api<SavedSearch[]>("/api/searches").then(setSearches);
  }, []);

  useEffect(() => {
    if (!searchId && searches && searches.length) navigate(`/recherches/${searches[0].id}`, { replace: true });
  }, [searchId, searches, navigate]);

  const current = searches?.find((s) => String(s.id) === searchId) ?? null;

  return (
    <div className="split">
      <aside className="panel sidebar">
        <div className="row" style={{ marginBottom: 6 }}>
          <strong>Recherches</strong>
          <span className="spacer" />
          <Link className="btn" to="/recherches/nouvelle">+ Nouvelle</Link>
        </div>
        {searches === null && <div className="muted">Chargement…</div>}
        {searches?.length === 0 && (
          <p className="muted small">Aucune recherche pour l'instant. Créez la première.</p>
        )}
        {searches?.map((s) => (
          <NavLink key={s.id} to={`/recherches/${s.id}`}>
            <span>{s.name}{!s.active && <span className="faint"> (inactive)</span>}</span>
            {!s.shared && <span className="faint small">privée</span>}
          </NavLink>
        ))}
      </aside>
      <section>{current ? <Feed search={current} /> : searches?.length ? null : <Welcome />}</section>
    </div>
  );
}

function Welcome() {
  return (
    <div className="panel">
      <h1>Bienvenue</h1>
      <p>
        Créez une recherche enregistrée pour recevoir chaque matin les nouveaux marchés de services qui vous
        concernent, avec un score et un résumé générés par IA.
      </p>
      <Link className="btn primary" to="/recherches/nouvelle">Créer une recherche</Link>
    </div>
  );
}

function Feed({ search }: { search: SavedSearch }) {
  const { me } = useMe();
  const navigate = useNavigate();
  const [items, setItems] = useState<FeedItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [sort, setSort] = useState<Sort>("score");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [minScore, setMinScore] = useState<string>("");
  const [selected, setSelected] = useState(0);
  const [help, setHelp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tableRef = useRef<HTMLTableSectionElement>(null);

  const load = useCallback(() => {
    const params = new URLSearchParams({ sort, unread_only: String(unreadOnly), limit: "500" });
    if (minScore) params.set("min_score", minScore);
    setError(null);
    api<{ total: number; items: FeedItem[] }>(`/api/searches/${search.id}/matches?${params}`)
      .then((r) => {
        setItems(r.items);
        setTotal(r.total);
        setSelected(0);
      })
      .catch((e) => setError(e.message));
  }, [search.id, sort, unreadOnly, minScore]);
  useEffect(load, [load]);

  const patch = (id: number, change: Partial<FeedItem>) =>
    setItems((cur) => cur?.map((i) => (i.id === id ? { ...i, ...change } : i)) ?? cur);

  const setRead = useCallback(async (item: FeedItem, read: boolean) => {
    patch(item.id, { unread: !read });
    await api(`/api/procedures/${item.id}/read`, { method: "PUT", body: { read } });
  }, []);
  const toggleFavorite = useCallback(async (item: FeedItem) => {
    patch(item.id, { favorite: !item.favorite });
    await api(`/api/procedures/${item.id}/favorite`, { method: item.favorite ? "DELETE" : "PUT" });
  }, []);
  const setStatus = async (item: FeedItem, status: string) => {
    patch(item.id, { team_status: status });
    await api(`/api/procedures/${item.id}/state`, { method: "PUT", body: { status } });
  };
  const setFeedback = useCallback(async (item: FeedItem, relevant: boolean) => {
    patch(item.id, { feedback: relevant });
    await api(`/api/searches/${search.id}/matches/${item.id}/feedback`, { method: "PUT", body: { relevant } });
  }, [search.id]);
  const open = useCallback((item: FeedItem) => {
    if (item.unread) void setRead(item, true);
    navigate(`/procedures/${item.id}`);
  }, [navigate, setRead]);

  // Keyboard shortcuts (spec §7): j/k, Enter/o, r, f, +/-, ?.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName) || e.metaKey || e.ctrlKey) return;
      if (!items?.length) return;
      const item = items[selected];
      if (e.key === "j") setSelected((s) => Math.min(s + 1, items.length - 1));
      else if (e.key === "k") setSelected((s) => Math.max(s - 1, 0));
      else if (e.key === "Enter" || e.key === "o") open(item);
      else if (e.key === "r") void setRead(item, item.unread);
      else if (e.key === "f") void toggleFavorite(item);
      else if (e.key === "+") void setFeedback(item, true);
      else if (e.key === "-") void setFeedback(item, false);
      else if (e.key === "?") setHelp((h) => !h);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items, selected, open, setRead, toggleFavorite, setFeedback]);

  useEffect(() => {
    tableRef.current?.children[selected]?.scrollIntoView({ block: "nearest" });
  }, [selected]);

  const unreadCount = useMemo(() => items?.filter((i) => i.unread).length ?? 0, [items]);
  const canEdit = search.owner_id === me.id || me.is_admin;

  return (
    <>
      <div className="panel">
        <div className="row">
          <h1 style={{ margin: 0 }}>{search.name}</h1>
          <span className="badge">{total}</span>
          {unreadCount > 0 && <span className="badge accent" title="non lus">{unreadCount} non lus</span>}
          <span className="spacer" />
          <a className="btn" href={`/api/searches/${search.id}/export.csv?sort=${sort}`}>Export CSV</a>
          {canEdit && <Link className="btn" to={`/recherches/${search.id}/modifier`}>Modifier</Link>}
          <button onClick={() => setHelp(true)} title="Raccourcis clavier">?</button>
        </div>
        {search.nl_description && <p className="muted" style={{ margin: "6px 0 0" }}>{search.nl_description}</p>}
        <div className="row" style={{ marginTop: 10 }}>
          <label style={{ margin: 0 }}>Trier par</label>
          <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
            <option value="score">Score IA</option>
            <option value="deadline">Date limite</option>
            <option value="published">Date de publication</option>
            <option value="amount">Montant</option>
          </select>
          <label style={{ margin: 0 }}>
            <input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} /> Non lus seulement
          </label>
          <label style={{ margin: 0 }}>Score minimum</label>
          <select value={minScore} onChange={(e) => setMinScore(e.target.value)}>
            <option value="">—</option>
            <option value="40">40</option>
            <option value="60">60</option>
            <option value="80">80</option>
          </select>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      {items === null ? (
        <p className="muted">Chargement…</p>
      ) : items.length === 0 ? (
        <div className="panel muted" style={{ marginTop: 12 }}>Aucun résultat avec ces critères.</div>
      ) : (
        <table className="feed" style={{ marginTop: 12 }}>
          <thead>
            <tr>
              <th style={{ width: 14 }} />
              <th style={{ width: 54 }}>Score</th>
              <th>Objet · acheteur</th>
              <th className="hide-sm" style={{ width: 70 }}>Dépt</th>
              <th className="hide-sm" style={{ width: 80 }}>Montant</th>
              <th style={{ width: 130 }}>Date limite</th>
              <th className="hide-sm" style={{ width: 110 }}>Statut</th>
              <th className="hide-sm" style={{ width: 92 }} />
            </tr>
          </thead>
          <tbody ref={tableRef}>
            {items.map((item, idx) => {
              const d = daysLeft(item.deadline_at);
              return (
                <tr key={item.id} className={`${item.unread ? "unread" : ""} ${idx === selected ? "selected" : ""}`}
                    onClick={() => open(item)} onMouseEnter={() => setSelected(idx)}>
                  <td>{item.unread && <span className="dot" title="non lu" />}</td>
                  <td><span className={scoreClass(item.score)}>{item.score ?? "—"}</span></td>
                  <td>
                    <div className="title">{item.title}</div>
                    <div className="small muted">{item.buyer ?? "Acheteur non précisé"}</div>
                    {item.why && <div className="small" style={{ marginTop: 2 }}>{item.why}</div>}
                    {(item.red_flags.length > 0 || item.prefilter.zone_unknown) && (
                      <div className="flags">⚠ {[...item.red_flags, ...(item.prefilter.zone_unknown ? ["zone non précisée"] : [])].join(" · ")}</div>
                    )}
                  </td>
                  <td className="hide-sm small">{item.departments.join(", ") || "—"}</td>
                  <td className="hide-sm small nowrap">{fmtMoney(item.estimated_value)}</td>
                  <td className="small nowrap" style={d !== null && d <= 7 ? { color: "var(--danger)", fontWeight: 600 } : undefined}>
                    {fmtDeadline(item.deadline_at)}
                  </td>
                  <td className="hide-sm"><StatusSelect compact value={item.team_status} onChange={(s) => setStatus(item, s)} /></td>
                  <td className="nowrap hide-sm" onClick={(e) => e.stopPropagation()}>
                    <button className={`icon ${item.favorite ? "on" : ""}`} title="Favori (f)" onClick={() => toggleFavorite(item)}>
                      {item.favorite ? "★" : "☆"}
                    </button>
                    <button className="icon" title="Pertinent (+)" style={{ opacity: item.feedback === true ? 1 : 0.35 }}
                            onClick={() => setFeedback(item, true)}>👍</button>
                    <button className="icon" title="Non pertinent (-)" style={{ opacity: item.feedback === false ? 1 : 0.35 }}
                            onClick={() => setFeedback(item, false)}>👎</button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {help && <ShortcutsHelp onClose={() => setHelp(false)} />}
    </>
  );
}

function ShortcutsHelp({ onClose }: { onClose: () => void }) {
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>Raccourcis clavier</h2>
        <table className="simple">
          <tbody>
            <tr><td><kbd>j</kbd> / <kbd>k</kbd></td><td>avis suivant / précédent</td></tr>
            <tr><td><kbd>Entrée</kbd> ou <kbd>o</kbd></td><td>ouvrir la fiche</td></tr>
            <tr><td><kbd>r</kbd></td><td>marquer lu / non lu</td></tr>
            <tr><td><kbd>f</kbd></td><td>favori</td></tr>
            <tr><td><kbd>+</kbd> / <kbd>-</kbd></td><td>pertinent / non pertinent (améliore le score IA)</td></tr>
            <tr><td><kbd>?</kbd></td><td>afficher / masquer cette aide</td></tr>
          </tbody>
        </table>
        <div style={{ marginTop: 12, textAlign: "right" }}><button onClick={onClose}>Fermer</button></div>
      </div>
    </div>
  );
}
