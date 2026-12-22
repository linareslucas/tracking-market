import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router-dom";
import { useMe } from "../App";
import { api, FeaturedItem, FeedItem, hasTopic, SavedSearch } from "../api";
import Icon from "../components/Icon";
import ProcedureMeta from "../components/ProcedureMeta";
import Score from "../components/Score";
import StatusSelect from "../components/StatusSelect";
import { Skeleton } from "./Explore";

type Sort = "score" | "deadline" | "published" | "amount";
const PAGE = 60;

export default function SearchesPage() {
  const { searchId } = useParams();
  const { me } = useMe();
  const navigate = useNavigate();
  const [searches, setSearches] = useState<SavedSearch[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    document.title = "Mes recherches — Tracking Market";
    api<SavedSearch[]>("/api/searches").then(setSearches).catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    if (!searchId && searches?.length) navigate(`/recherches/${searches[0].id}`, { replace: true });
  }, [searchId, searches, navigate]);

  const current = searches?.find((s) => String(s.id) === searchId) ?? null;

  return (
    <>
      <div className="page-head with-action">
        <div>
          <h1>Mes recherches <em>personnalisées</em></h1>
          <p>Chaque matin, l'outil cherche pour vous et l'IA note ce qu'il trouve.</p>
        </div>
        <Link className="btn primary" to="/recherches/nouvelle"><Icon name="plus" />Nouvelle recherche</Link>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      {searches?.length === 0 ? (
        <div className="empty">
          <h2>Créez votre première recherche</h2>
          <p>Donnez quelques mots-clés : les nouveaux marchés correspondants arriveront ici et dans votre e-mail du matin.</p>
          <Link className="btn primary" to="/recherches/nouvelle">Créer une recherche</Link>
        </div>
      ) : (
        <div className="split">
          <aside className="sidebar" aria-label="Mes recherches">
            {searches?.map((s) => (
              <div key={s.id} className={`search-tab ${s.id === current?.id ? "active" : ""}`}>
                <NavLink to={`/recherches/${s.id}`}>
                  <span className="tab-name">{s.name}</span>
                  <span className="tab-sub">
                    {!hasTopic(s) ? "À compléter" : !s.active ? "En pause" : s.shared ? "Partagée" : "Privée"}
                  </span>
                </NavLink>
                {(s.owner_id === me.id || me.is_admin) && (
                  <Link className="tab-edit" to={`/recherches/${s.id}/modifier`} title={`Modifier « ${s.name} »`}
                        aria-label={`Modifier ${s.name}`}><Icon name="edit" size={16} /></Link>
                )}
              </div>
            ))}
          </aside>
          <section>
            {current ? <Feed key={current.id} search={current} /> : searches && searchId ? (
              <div className="empty"><h2>Recherche introuvable</h2><p>Elle a peut-être été supprimée.</p></div>
            ) : <Skeleton />}
          </section>
        </div>
      )}
    </>
  );
}

function Feed({ search }: { search: SavedSearch }) {
  const { me } = useMe();
  const navigate = useNavigate();
  const [featured, setFeatured] = useState<FeaturedItem | null>(null);
  const [items, setItems] = useState<FeedItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [shown, setShown] = useState(PAGE);
  const [sort, setSort] = useState<Sort>("score");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [minScore, setMinScore] = useState("");
  const [selected, setSelected] = useState(0);
  const [help, setHelp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const load = useCallback(() => {
    const params = new URLSearchParams({ sort, unread_only: String(unreadOnly), limit: "500" });
    if (minScore) params.set("min_score", minScore);
    setError(null);
    let stale = false;
    api<{ total: number; items: FeedItem[] }>(`/api/searches/${search.id}/matches?${params}`)
      .then((r) => {
        if (stale) return;
        setItems(r.items);
        setTotal(r.total);
        setSelected(0);
        setShown(PAGE);
      })
      .catch((e) => !stale && setError(e.message));
    return () => { stale = true; };
  }, [search.id, sort, unreadOnly, minScore]);
  useEffect(load, [load]);
  useEffect(() => {
    if (!hasTopic(search)) return;
    let stale = false;
    // An extra: the list stays usable without it.
    api<{ item: FeaturedItem | null }>(`/api/searches/${search.id}/featured`).then((r) => !stale && setFeatured(r.item)).catch(() => {});
    return () => { stale = true; };
  }, [search]);

  const patch = (id: number, change: Partial<FeedItem>) =>
    setItems((cur) => cur?.map((i) => (i.id === id ? { ...i, ...change } : i)) ?? cur);
  /** Shows the change at once, and puts the old value back if the server refuses it. */
  const apply = useCallback(async (item: FeedItem, change: Partial<FeedItem>, path: string, method: string, body?: unknown) => {
    patch(item.id, change);
    try {
      await api(path, { method, body });
    } catch (e) {
      patch(item.id, Object.fromEntries(Object.keys(change).map((k) => [k, item[k as keyof FeedItem]])));
      setError((e as Error).message);
    }
  }, []);

  const setRead = useCallback((item: FeedItem, read: boolean) =>
    apply(item, { unread: !read }, `/api/procedures/${item.id}/read`, "PUT", { read }), [apply]);
  const toggleFavorite = useCallback((item: FeedItem) =>
    apply(item, { favorite: !item.favorite }, `/api/procedures/${item.id}/favorite`, item.favorite ? "DELETE" : "PUT"), [apply]);
  const setStatus = (item: FeedItem, status: string) =>
    apply(item, { team_status: status }, `/api/procedures/${item.id}/state`, "PUT", { status });
  const setFeedback = useCallback((item: FeedItem, relevant: boolean) =>
    apply(item, { feedback: relevant }, `/api/searches/${search.id}/matches/${item.id}/feedback`, "PUT", { relevant }), [apply, search.id]);
  const open = useCallback((item: FeedItem) => {
    if (item.unread) void setRead(item, true);
    navigate(`/procedures/${item.id}`);
  }, [navigate, setRead]);

  // "À la une" sits above the list, not twice in it; a filtered list is shown as asked.
  const top = unreadOnly || minScore ? null : featured;
  const listed = useMemo(() => items?.filter((i) => i.id !== top?.id) ?? [], [items, top]);
  const visible = useMemo(() => listed.slice(0, shown), [listed, shown]);

  // Keyboard shortcuts (spec §7): j/k, Enter/o, r, f, +/-, ?.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName) || e.metaKey || e.ctrlKey) return;
      if (e.key === "Escape") return setHelp(false);
      if (e.key === "Enter" && ["A", "BUTTON"].includes(target.tagName)) return;
      if (!visible.length) return;
      const item = visible[selected];
      const go = (i: number) => {
        setSelected(i);
        listRef.current?.children[i]?.scrollIntoView({ block: "nearest" });
      };
      if (e.key === "j") go(Math.min(selected + 1, visible.length - 1));
      else if (e.key === "k") go(Math.max(selected - 1, 0));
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
  }, [visible, selected, open, setRead, toggleFavorite, setFeedback]);

  const unreadCount = useMemo(() => items?.filter((i) => i.unread).length ?? 0, [items]);
  const canEdit = search.owner_id === me.id || me.is_admin;
  const words = [...(search.keywords.any ?? []), ...(search.keywords.all ?? [])];

  const excluded = search.keywords.exclude ?? [];

  return (
    <>
      <div className="feed-head">
        <div className="row">
          <h2>{search.name}</h2>
          <span className="spacer" />
          <a className="btn" href={`/api/searches/${search.id}/export.csv?sort=${sort}`}><Icon name="download" />CSV</a>
          {canEdit && <Link className="btn" to={`/recherches/${search.id}/modifier`}><Icon name="edit" />Modifier</Link>}
        </div>
        {search.nl_description && <p className="muted">{search.nl_description}</p>}
        {(words.length > 0 || excluded.length > 0) && (
          <div className="chips">
            {words.map((w) => <span className="chip chip-word" key={w}>{w}</span>)}
            {excluded.map((w) => <span className="chip chip-minus" key={w}>sans {w}</span>)}
          </div>
        )}
      </div>

      {!hasTopic(search) && (
        <div className="notice-box">
          <Icon name="alert" />
          <div><b>Cette recherche n'a pas encore de mot-clé.</b> Elle ramène donc tous les marchés en cours.</div>
          {canEdit && <Link className="btn primary" to={`/recherches/${search.id}/modifier`}>Ajouter des mots-clés</Link>}
        </div>
      )}

      <div className="toolbar">
        <span className="count"><b>{total.toLocaleString("fr-FR")}</b> marché{total > 1 ? "s" : ""}{unreadCount > 0 && ` · ${unreadCount} non lu${unreadCount > 1 ? "s" : ""}`}</span>
        <span className="spacer" />
        <label className="switch"><input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} /><span>Non lus</span></label>
        <select aria-label="Score minimum" value={minScore} onChange={(e) => setMinScore(e.target.value)}>
          <option value="">Tous les scores</option>
          <option value="40">40 % et plus</option>
          <option value="60">60 % et plus</option>
          <option value="80">80 % et plus</option>
        </select>
        <select aria-label="Trier par" value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
          <option value="score">Meilleur score</option>
          <option value="deadline">Date limite proche</option>
          <option value="published">Les plus récents</option>
          <option value="amount">Montant décroissant</option>
        </select>
        <button className="icon hide-sm" onClick={() => setHelp(true)} title="Raccourcis clavier" aria-label="Raccourcis clavier"><Icon name="keyboard" /></button>
      </div>

      {error && <div className="error" role="alert">{error}</div>}
      {top && items && (
        <article className="featured">
          <Score value={top.score} large />
          <div className="featured-main">
            <div className="kicker"><Icon name="trophy" size={16} />À la une · le marché qui correspond le mieux à l'agence</div>
            <h3><Link to={`/procedures/${top.id}`} onClick={() => void setRead(top, true)}>{top.title ?? "Sans titre"}</Link></h3>
            <div className="featured-buyer">{top.buyer ?? "Acheteur non précisé"}</div>
            {(top.fit_reason || top.why) && <p>{top.fit_reason ?? top.why}</p>}
            <ProcedureMeta item={top} />
          </div>
        </article>
      )}
      {items === null ? (!error && <Skeleton />) : items.length === 0 && !top ? (
        <div className="empty"><h2>Rien pour l'instant</h2><p>Aucun marché ne correspond à ces critères.</p></div>
      ) : (
        <div className="cards" ref={listRef}>
          {visible.map((item, idx) => {
            const flags = [...item.red_flags, ...(item.prefilter.zone_unknown ? ["zone non précisée"] : [])];
            return (
              <article key={item.id} className={`card-row ${item.unread ? "unread" : ""} ${idx === selected ? "selected" : ""}`}>
                <Score value={item.score} />
                <div className="card-main">
                  <div className="buyer">{item.unread && <span className="dot" title="Non lu" />}{item.buyer ?? "Acheteur non précisé"}</div>
                  <h3><Link to={`/procedures/${item.id}`} onClick={() => item.unread && void setRead(item, true)}>{item.title ?? "Sans titre"}</Link></h3>
                  {item.why && <p className="excerpt">{item.why}</p>}
                  {flags.length > 0 && <div className="flags"><Icon name="alert" size={14} />{flags.join(" · ")}</div>}
                  <ProcedureMeta item={item} />
                </div>
                <div className="card-side">
                  <StatusSelect value={item.team_status} onChange={(s) => void setStatus(item, s)} />
                  <div className="row">
                    <button className={`icon ${item.feedback === true ? "yes" : ""}`} title="Pertinent (+)" aria-label="Pertinent"
                            aria-pressed={item.feedback === true} onClick={() => void setFeedback(item, true)}><Icon name="up" /></button>
                    <button className={`icon ${item.feedback === false ? "no" : ""}`} title="Non pertinent (-)" aria-label="Non pertinent"
                            aria-pressed={item.feedback === false} onClick={() => void setFeedback(item, false)}><Icon name="down" /></button>
                    <button className={`icon ${item.favorite ? "on" : ""}`} title="Favori (f)" aria-label="Favori"
                            aria-pressed={item.favorite} onClick={() => void toggleFavorite(item)}><Icon name="star" fill={item.favorite} /></button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
      {items && shown < listed.length && (
        <div className="more"><button onClick={() => setShown((n) => n + PAGE)}>Afficher plus de marchés</button></div>
      )}
      {items && shown >= listed.length && items.length < total && (
        <p className="tip">Les {items.length} premiers marchés sont affichés. Ajoutez des critères pour affiner.</p>
      )}
      {help && <ShortcutsHelp onClose={() => setHelp(false)} />}
    </>
  );
}

function ShortcutsHelp({ onClose }: { onClose: () => void }) {
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-label="Raccourcis clavier" onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>Raccourcis clavier</h2>
        <table className="simple">
          <tbody>
            <tr><td><kbd>j</kbd> / <kbd>k</kbd></td><td>marché suivant / précédent</td></tr>
            <tr><td><kbd>Entrée</kbd> ou <kbd>o</kbd></td><td>ouvrir la fiche</td></tr>
            <tr><td><kbd>r</kbd></td><td>marquer lu / non lu</td></tr>
            <tr><td><kbd>f</kbd></td><td>favori</td></tr>
            <tr><td><kbd>+</kbd> / <kbd>-</kbd></td><td>pertinent / non pertinent (améliore le score IA)</td></tr>
            <tr><td><kbd>?</kbd></td><td>afficher / masquer cette aide</td></tr>
          </tbody>
        </table>
        <div style={{ marginTop: 12, textAlign: "right" }}><button autoFocus onClick={onClose}>Fermer</button></div>
      </div>
    </div>
  );
}
