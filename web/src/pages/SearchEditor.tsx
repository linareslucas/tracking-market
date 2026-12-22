import { FormEvent, useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, hasTopic, SavedSearch, SearchFilters, SearchKeywords } from "../api";
import Icon from "../components/Icon";
import ProcedureMeta from "../components/ProcedureMeta";
import TagInput, { Option } from "../components/TagInput";

interface Zones {
  regions: { code: string; name: string }[];
  departments: { code: string; name: string; region_code: string }[];
}
interface Preview {
  count: number;
  sample: { id: number; title: string; buyer: string | null; deadline_at: string | null; estimated_value: string | null; departments: string[]; status: string }[];
}

const EMPTY_FILTERS: SearchFilters = {
  cpv: [], departments: [], regions: [], amount_min: null, amount_max: null, procedure_types: [],
  statuses: ["open", "planned"], buyers_include: [], buyers_exclude: [], min_days_left: null,
};
const EMPTY_KEYWORDS: SearchKeywords = { any: [], all: [], exclude: [] };

export default function SearchEditor() {
  const { searchId } = useParams();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [shared, setShared] = useState(true);
  const [active, setActive] = useState(true);
  const [filters, setFilters] = useState<SearchFilters>(EMPTY_FILTERS);
  const [keywords, setKeywords] = useState<SearchKeywords>(EMPTY_KEYWORDS);
  const [zones, setZones] = useState<Zones | null>(null);
  const [cpvLabels, setCpvLabels] = useState<Record<string, string>>({});
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [counting, setCounting] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [loaded, setLoaded] = useState(!searchId);
  const [params] = useSearchParams();

  // "Suivre cette recherche" on the search page: start from the words typed there.
  useEffect(() => {
    if (searchId) return;
    const words = params.getAll("mot");
    const regions = params.getAll("region");
    if (!words.length) return;
    setName(words.join(" ").slice(0, 200));
    setKeywords(words.length === 1 ? { any: words, all: [], exclude: params.getAll("sans") }
      : { any: [], all: words, exclude: params.getAll("sans") });
    setFilters({ ...EMPTY_FILTERS, regions });
  }, [searchId, params]);

  useEffect(() => {
    document.title = `${searchId ? "Modifier une recherche" : "Nouvelle recherche"} — Tracking Market`;
  }, [searchId]);
  useEffect(() => {
    api<Zones>("/api/referentials/zones").then(setZones);
  }, []);
  useEffect(() => {
    if (!searchId) return;
    api<SavedSearch[]>("/api/searches").then((all) => {
      const s = all.find((x) => String(x.id) === searchId);
      if (!s) return setError("Recherche introuvable.");
      setName(s.name);
      setDescription(s.nl_description ?? "");
      setShared(s.shared);
      setActive(s.active);
      setFilters({ ...EMPTY_FILTERS, ...s.filters });
      setKeywords({ ...EMPTY_KEYWORDS, ...s.keywords });
      setLoaded(true);
      setShowAdvanced((s.filters.cpv ?? []).length > 0 || (s.keywords.all ?? []).length > 0);
      (s.filters.cpv ?? []).forEach((code) =>
        api<{ code: string; label: string }[]>(`/api/referentials/cpv?q=${code}&limit=1`).then(([hit]) => {
          if (hit) setCpvLabels((l) => ({ ...l, [hit.code]: hit.label }));
        }),
      );
    }).catch((e) => setError(e.message));
  }, [searchId]);

  const cpvSuggest = useCallback(async (q: string): Promise<Option[]> => {
    const r = await api<{ code: string; label: string }[]>(`/api/referentials/cpv?q=${encodeURIComponent(q)}`);
    setCpvLabels((l) => ({ ...l, ...Object.fromEntries(r.map((c) => [c.code, c.label])) }));
    return r.map((c) => ({ value: c.code, label: `${c.code} — ${c.label}` }));
  }, []);
  const regionSuggest = useCallback(
    (q: string): Option[] =>
      (zones?.regions ?? [])
        .filter((r) => r.name.toLowerCase().includes(q.toLowerCase()))
        .map((r) => ({ value: r.code, label: r.name })),
    [zones],
  );
  const depSuggest = useCallback(
    (q: string): Option[] =>
      (zones?.departments ?? [])
        .filter((d) => d.code.startsWith(q) || d.name.toLowerCase().includes(q.toLowerCase()))
        .map((d) => ({ value: d.code, label: `${d.code} — ${d.name}` })),
    [zones],
  );

  const body = () => ({ name, nl_description: description || null, shared, active, filters, keywords });

  const ready = hasTopic({ filters, keywords });

  // Live preview: refreshed shortly after each change of the criteria.
  useEffect(() => {
    if (!ready || !loaded) { setPreview(null); setCounting(false); return; }
    const ctl = new AbortController();
    setCounting(true);
    const t = setTimeout(() => {
      api<Preview>("/api/searches/preview", { method: "POST", body: { name: "aperçu", filters, keywords }, signal: ctl.signal })
        .then((r) => { setPreview(r); setError(null); setCounting(false); })
        .catch((e) => { if (!ctl.signal.aborted) { setError(e.message); setCounting(false); } });
    }, 450);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [filters, keywords, ready, loaded]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const saved = await api<SavedSearch>(searchId ? `/api/searches/${searchId}` : "/api/searches", {
        method: searchId ? "PUT" : "POST",
        body: body(),
      });
      navigate(`/recherches/${saved.id}`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!searchId || !confirm("Supprimer définitivement cette recherche et ses résultats ?")) return;
    try {
      await api(`/api/searches/${searchId}`, { method: "DELETE" });
      navigate("/recherches");
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const num = (v: string) => (v === "" ? null : Number(v));
  const regionName = (c: string) => zones?.regions.find((r) => r.code === c)?.name ?? c;
  const depName = (c: string) => {
    const d = zones?.departments.find((x) => x.code === c);
    return d ? `${d.code} ${d.name}` : c;
  };

  const advanced = filters.cpv.length + keywords.all.length + filters.buyers_include.length + filters.buyers_exclude.length +
    [filters.amount_min, filters.amount_max, filters.min_days_left].filter((v) => v !== null).length;

  return (
    <form onSubmit={save} className="editor">
      <div className="page-head">
        <h1>{searchId ? <>Modifier <em>{name || "la recherche"}</em></> : <>Nouvelle <em>recherche</em></>}</h1>
        <p>Quelques mots-clés suffisent. L'aperçu se met à jour pendant que vous écrivez.</p>
      </div>

      <div className="editor-grid">
        <div>
          <section className="step">
            <span className="step-n">1</span>
            <div>
              <h2>Que cherchez-vous ?</h2>
              <label htmlFor="any" className="lead">Mots-clés</label>
              <TagInput id="any" tone="plus" values={keywords.any} onChange={(any) => setKeywords({ ...keywords, any })}
                        placeholder="design de service, parcours usager, UX…" />
              <div className="field-hint">Entrée ou virgule pour ajouter. Un marché est retenu dès qu'il contient l'un d'eux, au singulier comme au pluriel.</div>
              <label htmlFor="exclude" className="lead">Mots-clés à exclure</label>
              <TagInput id="exclude" tone="minus" values={keywords.exclude} onChange={(exclude) => setKeywords({ ...keywords, exclude })}
                        placeholder="impression, mobilier urbain…" />
              <div className="field-hint">Un marché qui contient l'un de ces mots est écarté.</div>
            </div>
          </section>

          <section className="step">
            <span className="step-n">2</span>
            <div>
              <h2>Expliquez-le à l'IA</h2>
              <textarea id="desc" aria-label="Description pour l'IA" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={4000}
                        placeholder="Ex. : nous faisons du conseil et de la création pour des collectivités. Nous ne faisons ni impression seule, ni mobilier urbain." />
              <div className="field-hint">Dites ce que vous faites et ce que vous refusez : plus c'est précis, plus les notes sont justes.</div>
            </div>
          </section>

          <section className="step">
            <span className="step-n">3</span>
            <div>
              <h2>Où ?</h2>
              <div className="pair">
                <div>
                  <label htmlFor="regions" className="lead">Régions</label>
                  <TagInput id="regions" values={filters.regions} onChange={(regions) => setFilters({ ...filters, regions })} freeText={false}
                            suggest={regionSuggest} labelFor={regionName} placeholder="Toute la France" />
                </div>
                <div>
                  <label htmlFor="deps" className="lead">Départements</label>
                  <TagInput id="deps" values={filters.departments} onChange={(departments) => setFilters({ ...filters, departments })}
                            freeText={false} suggest={depSuggest} labelFor={depName} placeholder="Code ou nom" />
                </div>
              </div>
              <div className="field-hint">Les marchés sans lieu indiqué sont gardés et signalés.</div>
            </div>
          </section>

          <details className="advanced" open={showAdvanced} onToggle={(e) => setShowAdvanced(e.currentTarget.open)}>
            <summary><Icon name="settings" />Options avancées<span className="muted small">codes CPV, montant, acheteurs…</span>
              {advanced > 0 && <span className="badge accent">{advanced}</span>}<Icon name="chevron" /></summary>
            <label htmlFor="cpv" className="lead">Codes CPV <span className="opt">facultatif</span></label>
            <TagInput id="cpv" values={filters.cpv} onChange={(cpv) => setFilters({ ...filters, cpv })} freeText={false}
                      suggest={cpvSuggest} labelFor={(c) => (cpvLabels[c] ? `${c} ${cpvLabels[c]}` : c)}
                      placeholder="Tapez un mot (conseil, communication…) ou un code" />
            <div className="field-hint">Élargit la recherche : les marchés de ces catégories s'ajoutent à ceux trouvés par mots-clés.</div>
            <label htmlFor="all" className="lead">Mots-clés obligatoires</label>
            <TagInput id="all" values={keywords.all} onChange={(all) => setKeywords({ ...keywords, all })} placeholder="Tous doivent être présents" />
            <div className="pair three">
              <div>
                <label htmlFor="amin" className="lead">Montant min. (€ HT)</label>
                <input id="amin" type="number" min={0} value={filters.amount_min ?? ""} onChange={(e) => setFilters({ ...filters, amount_min: num(e.target.value) })} />
              </div>
              <div>
                <label htmlFor="amax" className="lead">Montant max. (€ HT)</label>
                <input id="amax" type="number" min={0} value={filters.amount_max ?? ""} onChange={(e) => setFilters({ ...filters, amount_max: num(e.target.value) })} />
              </div>
              <div>
                <label htmlFor="days" className="lead">Jours restants min.</label>
                <input id="days" type="number" min={0} max={365} value={filters.min_days_left ?? ""} onChange={(e) => setFilters({ ...filters, min_days_left: num(e.target.value) })} />
              </div>
            </div>
            <div className="field-hint">Les marchés sans montant publié sont gardés.</div>
            <div className="pair">
              <div>
                <label htmlFor="bin" className="lead">Acheteurs à cibler</label>
                <TagInput id="bin" values={filters.buyers_include} onChange={(buyers_include) => setFilters({ ...filters, buyers_include })} placeholder="Nom ou SIRET" />
              </div>
              <div>
                <label htmlFor="bex" className="lead">Acheteurs à exclure</label>
                <TagInput id="bex" values={filters.buyers_exclude} onChange={(buyers_exclude) => setFilters({ ...filters, buyers_exclude })} placeholder="Nom ou SIRET" />
              </div>
            </div>
          </details>

          <section className="step">
            <span className="step-n">4</span>
            <div>
              <h2>Donnez-lui un nom</h2>
              <input id="name" aria-label="Nom de la recherche" className="wide" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200}
                     placeholder="Ex. : Design de service" />
              <label className="switch"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
                <span>Recevoir les nouveaux marchés dans l'e-mail du matin</span></label>
              <label className="switch"><input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} />
                <span>Partager avec l'équipe</span></label>
            </div>
          </section>
        </div>

        <aside className="preview" aria-live="polite">
          <h2>Aperçu</h2>
          {!ready ? (
            <p>Ajoutez un premier mot-clé pour voir les marchés en cours qui correspondent.</p>
          ) : !preview ? (
            <p>{counting ? "Recherche en cours…" : "Aperçu indisponible."}</p>
          ) : (
            <div className={counting ? "is-busy" : ""}>
              <p className="big"><b>{preview.count >= 200 ? "200+" : preview.count}</b> marché{preview.count > 1 ? "s" : ""} en cours</p>
              {preview.count >= 200 && <p>C'est beaucoup : précisez vos mots-clés ou excluez-en.</p>}
              {preview.count === 0 && <p>Rien pour l'instant. Essayez un mot plus courant ou un synonyme.</p>}
              <ul>
                {preview.sample.slice(0, 8).map((p) => (
                  <li key={p.id}>
                    <Link to={`/procedures/${p.id}`} target="_blank">{p.title}</Link>
                    <div className="small">{p.buyer ?? "Acheteur non précisé"}</div>
                    <ProcedureMeta item={p} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </aside>
      </div>

      <div className="savebar">
        {error ? <span className="error" role="alert">{error}</span>
          : !ready ? <span className="muted small">Ajoutez au moins un mot-clé pour enregistrer.</span>
          : !name.trim() && <span className="muted small">Il ne manque que le nom.</span>}
        <span className="spacer" />
        {searchId && <button type="button" className="danger" aria-label="Supprimer la recherche" onClick={remove}><Icon name="trash" size={16} /><span className="hide-sm">Supprimer</span></button>}
        <Link className="btn" to={searchId ? `/recherches/${searchId}` : "/recherches"}>Annuler</Link>
        <button type="submit" className="primary" disabled={busy || !name.trim() || !ready || !loaded}>{busy ? "Enregistrement…" : "Enregistrer"}</button>
      </div>
    </form>
  );
}
