import { FormEvent, ReactNode, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ExploreItem, ExploreResult } from "../api";
import Icon from "../components/Icon";
import Logo from "../components/Logo";
import ProcedureMeta from "../components/ProcedureMeta";
import Shapes from "../components/Shapes";
import { fmtDate, PROCEDURE_STATUS_LABEL, TEAM_STATUS_LABEL } from "../format";

const EXAMPLES = ["design", "concertation", "site internet", "stratégie de communication"];
const PAGE = 20;

const plain = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

/** Bold the searched words, ignoring accents, as word prefixes (same rule as the server). */
function highlight(text: string, terms: string[]): ReactNode {
  const words = terms.flatMap((t) => plain(t).match(/[a-z0-9]+/g) ?? [])
    .filter((w) => w.length > 2)
    .map((w) => (w.length > 4 && /[sx]$/.test(w) ? w.slice(0, -1) : w));
  if (!words.length) return text;
  return text.split(/([\p{L}\p{N}]+)/u).map((part, i) =>
    i % 2 && words.some((w) => plain(part).startsWith(w)) ? <mark key={i}>{part}</mark> : part,
  );
}

/** Extract of the description around the first hit. */
function excerpt(item: ExploreItem, terms: string[]): string {
  const text = item.excerpt.replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
  const first = terms.map((t) => plain(t).slice(0, 6)).map((t) => plain(text).indexOf(t)).filter((i) => i > 0);
  const start = first.length ? Math.max(0, Math.min(...first) - 60) : 0;
  const from = start ? text.indexOf(" ", start) + 1 : 0;
  return (from ? "… " : "") + text.slice(from, from + 230) + (text.length > from + 230 ? " …" : "");
}

export default function ExplorePage() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const scope = params.get("etat") === "tous" ? "all" : "open";
  const sort = params.get("tri") ?? "relevance";
  const region = params.get("region") ?? "";
  const [text, setText] = useState(q);
  const [regions, setRegions] = useState<{ code: string; name: string }[]>([]);
  const [result, setResult] = useState<ExploreResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const current = useRef("");

  const url = (offset: number) => {
    const p = new URLSearchParams({ q, scope, sort, limit: String(PAGE), offset: String(offset) });
    if (region) p.set("region", region);
    return `/api/explore?${p}`;
  };
  const key = q.trim() ? url(0) : "";

  useEffect(() => setText(q), [q]);
  useEffect(() => {
    document.title = q ? `${q} — Tracking Market` : "Tracking Market";
  }, [q]);
  useEffect(() => {
    api<{ regions: { code: string; name: string }[] }>("/api/referentials/zones").then((z) => setRegions(z.regions)).catch(() => {});
  }, []);
  useEffect(() => {
    current.current = key;
    setError(null);
    if (!key) { setResult(null); setBusy(false); return; }
    const ctl = new AbortController();
    setBusy(true);
    api<ExploreResult>(key, { signal: ctl.signal })
      .then((r) => { setResult(r); setBusy(false); })
      .catch((e) => { if (!ctl.signal.aborted) { setError(e.message); setBusy(false); } });
    return () => ctl.abort();
  }, [key]);

  // "/" focuses the search box, as on most search engines.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "/" && !["INPUT", "SELECT", "TEXTAREA"].includes((e.target as HTMLElement).tagName)) {
        e.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const set = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value); else next.delete(name);
    setParams(next);
  };
  const submit = (e: FormEvent) => { e.preventDefault(); set("q", text.trim()); };
  const more = async () => {
    if (!result) return;
    const asked = key;
    setBusy(true);
    try {
      const next = await api<ExploreResult>(url(result.items.length));
      if (current.current === asked) setResult((r) => r && { ...next, items: [...r.items, ...next.items] });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      if (current.current === asked) setBusy(false);
    }
  };
  const toggleFavorite = async (item: ExploreItem) => {
    const flip = () => setResult((r) => r && { ...r, items: r.items.map((i) => (i.id === item.id ? { ...i, favorite: !i.favorite } : i)) });
    flip();
    try {
      await api(`/api/procedures/${item.id}/favorite`, { method: item.favorite ? "DELETE" : "PUT" });
    } catch (e) {
      flip();
      setError((e as Error).message);
    }
  };

  const box = (
    <form className="searchbox" role="search" onSubmit={submit}>
      <Icon name="search" size={22} />
      <input ref={input} aria-label="Rechercher un marché" value={text} autoFocus={!q} maxLength={300}
             placeholder="Un mot-clé, un métier, un acheteur…" onChange={(e) => setText(e.target.value)} />
      {text && (
        <button type="button" className="icon" aria-label="Effacer" onClick={() => { setText(""); input.current?.focus(); }}>
          <Icon name="close" />
        </button>
      )}
      <button className="primary" type="submit">Rechercher</button>
    </form>
  );

  // The home page of the search engine is a full-screen night scene (background on <body>).
  useEffect(() => {
    document.body.classList.toggle("night", !q);
    return () => document.body.classList.remove("night");
  }, [q]);

  if (!q) {
    return (
      <section className="hero">
        <Shapes /><Shapes />
        <div className="hero-in">
          <Logo size={58} light />
          <h1>Trouvez le marché qui vous <em>ressemble</em></h1>
          {box}
          <div className="examples">
            <span>Essayez</span>
            {EXAMPLES.map((e) => <Link key={e} to={`/?q=${encodeURIComponent(e)}`}>{e}</Link>)}
          </div>
        </div>
      </section>
    );
  }

  const terms = result?.terms ?? [];
  const save = new URLSearchParams();
  terms.forEach((t) => save.append("mot", t));
  result?.excluded.forEach((t) => save.append("sans", t));
  if (region) save.append("region", region);

  return (
    <div className="results">
      {box}
      <div className="toolbar">
        <div className="segmented" role="group" aria-label="État des marchés">
          <button aria-pressed={scope === "open"} onClick={() => set("etat", "")}>En cours</button>
          <button aria-pressed={scope === "all"} onClick={() => set("etat", "tous")}>Tous</button>
        </div>
        <select aria-label="Région" value={region} onChange={(e) => set("region", e.target.value)}>
          <option value="">Toute la France</option>
          {regions.map((r) => <option key={r.code} value={r.code}>{r.name}</option>)}
        </select>
        <select aria-label="Tri" value={sort} onChange={(e) => set("tri", e.target.value === "relevance" ? "" : e.target.value)}>
          <option value="relevance">Les plus pertinents</option>
          <option value="published">Les plus récents</option>
          <option value="deadline">Date limite proche</option>
          <option value="amount">Montant décroissant</option>
        </select>
        <span className="spacer" />
        {terms.length > 0 && (
          <Link className="btn" to={`/recherches/nouvelle?${save}`}><Icon name="target" />Suivre cette recherche</Link>
        )}
      </div>

      {error && <div className="error" role="alert">{error}</div>}
      {result && (
        <p className="count" aria-live="polite">
          <b>{result.total.toLocaleString("fr-FR")}</b> marché{result.total > 1 ? "s" : ""}{scope === "open" && " en cours"}
        </p>
      )}
      {!result && busy && <Skeleton />}
      {result?.total === 0 && (
        <div className="empty">
          <h2>Aucun marché trouvé</h2>
          <p>Essayez avec moins de mots{scope === "open" && ", ou incluez les marchés terminés"}.</p>
          {scope === "open" && <button className="primary" onClick={() => set("etat", "tous")}>Chercher dans tous les marchés</button>}
        </div>
      )}
      <div className={`cards ${busy ? "is-busy" : ""}`}>
        {result?.items.map((item) => (
          <article className="card-row" key={item.id}>
            <div className="card-main">
              <div className="buyer"><Icon name="building" size={15} />{highlight(item.buyer ?? "Acheteur non précisé", terms)}</div>
              <h2><Link to={`/procedures/${item.id}`}>{highlight(item.title ?? "Sans titre", terms)}</Link></h2>
              {item.excerpt && <p className="excerpt">{highlight(excerpt(item, terms), terms)}</p>}
              <div className="row">
                <ProcedureMeta item={item} />
                {item.status !== "open" && <span className="chip">{PROCEDURE_STATUS_LABEL[item.status] ?? item.status}</span>}
                {item.team_status !== "new" && <span className={`status-pill status-${item.team_status}`}>{TEAM_STATUS_LABEL[item.team_status]}</span>}
                <span className="small faint">Publié le {fmtDate(item.first_published_at)}</span>
              </div>
            </div>
            <button className={`icon ${item.favorite ? "on" : ""}`} aria-pressed={item.favorite} aria-label="Favori" title="Favori"
                    onClick={() => toggleFavorite(item)}><Icon name="star" fill={item.favorite} /></button>
          </article>
        ))}
      </div>
      {result && result.items.length < result.total && (
        <div className="more"><button onClick={more} disabled={busy}>{busy ? "Chargement…" : "Afficher plus de marchés"}</button></div>
      )}
      <p className="tip">Astuce : <code>"design de service"</code> cherche l'expression exacte, <code>-impression</code> exclut un mot.</p>
    </div>
  );
}

export function Skeleton() {
  return <div className="cards" aria-label="Chargement">{[0, 1, 2, 3].map((i) => <div key={i} className="card-row skeleton" />)}</div>;
}
