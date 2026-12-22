import { FormEvent, useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, SavedSearch, SearchFilters, SearchKeywords } from "../api";
import TagInput, { Option } from "../components/TagInput";
import { fmtDeadline, fmtMoney, PROCEDURE_STATUS_LABEL } from "../format";

interface Zones {
  regions: { code: string; name: string }[];
  departments: { code: string; name: string; region_code: string }[];
}
interface Preview {
  count: number;
  sample: { id: number; title: string; buyer: string | null; deadline_at: string | null; estimated_value: string | null; status: string }[];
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
      s.filters.cpv.forEach((code) =>
        api<{ code: string; label: string }[]>(`/api/referentials/cpv?q=${code}&limit=1`).then(([hit]) => {
          if (hit) setCpvLabels((l) => ({ ...l, [hit.code]: hit.label }));
        }),
      );
    });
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

  const runPreview = async () => {
    setError(null);
    setBusy(true);
    try {
      setPreview(await api<Preview>("/api/searches/preview", { method: "POST", body: body() }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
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
    await api(`/api/searches/${searchId}`, { method: "DELETE" });
    navigate("/recherches");
  };

  const num = (v: string) => (v === "" ? null : Number(v));
  const regionName = (c: string) => zones?.regions.find((r) => r.code === c)?.name ?? c;
  const depName = (c: string) => {
    const d = zones?.departments.find((x) => x.code === c);
    return d ? `${d.code} ${d.name}` : c;
  };

  return (
    <form onSubmit={save} className="grid2">
      <div className="panel">
        <h1>{searchId ? "Modifier la recherche" : "Nouvelle recherche"}</h1>

        <label htmlFor="name">Nom</label>
        <input id="name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} style={{ width: "100%" }}
               placeholder="Ex. : Communication collectivités" />

        <label htmlFor="desc">Ce que vous cherchez (en langage naturel)</label>
        <textarea id="desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={4000}
                  placeholder="Ex. : stratégie de communication, création graphique et campagnes pour des collectivités ; pas d'impression seule." />
        <div className="field-hint">Utilisé par l'IA pour noter chaque avis et expliquer pourquoi il correspond.</div>

        <h2>Sujet</h2>
        <p className="small muted" style={{ marginTop: 0 }}>
          Un avis est retenu s'il correspond à un code CPV <b>ou</b> à un mot-clé : cela rattrape les avis mal classés.
        </p>
        <label>Codes CPV (un code inclut tous ses sous-codes)</label>
        <TagInput values={filters.cpv} onChange={(cpv) => setFilters({ ...filters, cpv })} freeText={false}
                  suggest={cpvSuggest} labelFor={(c) => (cpvLabels[c] ? `${c} ${cpvLabels[c]}` : c)}
                  placeholder="Tapez un mot (conseil, communication…) ou un code" />
        <label>Mots-clés (au moins un)</label>
        <TagInput values={keywords.any} onChange={(any) => setKeywords({ ...keywords, any })}
                  placeholder="Entrée pour ajouter ; les expressions sont cherchées telles quelles" />
        <label>Mots-clés obligatoires (tous)</label>
        <TagInput values={keywords.all} onChange={(all) => setKeywords({ ...keywords, all })} />
        <label>Mots-clés à exclure</label>
        <TagInput values={keywords.exclude} onChange={(exclude) => setKeywords({ ...keywords, exclude })}
                  placeholder="Ex. : impression" />

        <h2>Filtres</h2>
        <label>Régions</label>
        <TagInput values={filters.regions} onChange={(regions) => setFilters({ ...filters, regions })} freeText={false}
                  suggest={regionSuggest} labelFor={regionName} placeholder="France entière si vide" />
        <label>Départements</label>
        <TagInput values={filters.departments} onChange={(departments) => setFilters({ ...filters, departments })}
                  freeText={false} suggest={depSuggest} labelFor={depName} placeholder="Code ou nom" />
        <div className="field-hint">Les avis sans localisation sont gardés et signalés « zone non précisée ».</div>
        <div className="row">
          <div>
            <label htmlFor="amin">Montant min. (€ HT)</label>
            <input id="amin" type="number" min={0} value={filters.amount_min ?? ""}
                   onChange={(e) => setFilters({ ...filters, amount_min: num(e.target.value) })} />
          </div>
          <div>
            <label htmlFor="amax">Montant max. (€ HT)</label>
            <input id="amax" type="number" min={0} value={filters.amount_max ?? ""}
                   onChange={(e) => setFilters({ ...filters, amount_max: num(e.target.value) })} />
          </div>
          <div>
            <label htmlFor="days">Jours restants min.</label>
            <input id="days" type="number" min={0} max={365} value={filters.min_days_left ?? ""}
                   onChange={(e) => setFilters({ ...filters, min_days_left: num(e.target.value) })} />
          </div>
        </div>
        <div className="field-hint">Les avis sans montant publié ne sont pas exclus par les montants.</div>
        <label>Acheteurs à cibler (nom ou SIRET)</label>
        <TagInput values={filters.buyers_include} onChange={(buyers_include) => setFilters({ ...filters, buyers_include })} />
        <label>Acheteurs à exclure</label>
        <TagInput values={filters.buyers_exclude} onChange={(buyers_exclude) => setFilters({ ...filters, buyers_exclude })} />

        <h2>Options</h2>
        <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> Partagée avec l'équipe
        </label>
        <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> Active (incluse dans le digest)
        </label>

        {error && <div className="error">{error}</div>}
        <div className="row" style={{ marginTop: 16 }}>
          <button type="submit" className="primary" disabled={busy || !name}>Enregistrer</button>
          <button type="button" onClick={runPreview} disabled={busy}>Aperçu</button>
          <Link className="btn" to={searchId ? `/recherches/${searchId}` : "/recherches"}>Annuler</Link>
          <span className="spacer" />
          {searchId && <button type="button" className="danger" onClick={remove}>Supprimer</button>}
        </div>
      </div>

      <div className="panel">
        <h2 style={{ marginTop: 0 }}>Aperçu</h2>
        {!preview && <p className="muted small">Cliquez sur « Aperçu » pour voir ce que la recherche aurait remonté parmi les procédures ouvertes.</p>}
        {preview && (
          <>
            <p><b>{preview.count >= 200 ? "200 ou plus" : preview.count}</b> procédure(s) ouverte(s) correspondent.
              {preview.count >= 200 && <span className="muted"> Ajoutez des critères pour affiner.</span>}</p>
            <table className="simple">
              <tbody>
                {preview.sample.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <Link to={`/procedures/${p.id}`} target="_blank">{p.title}</Link>
                      <div className="small muted">
                        {p.buyer ?? "—"} · {fmtMoney(p.estimated_value)} · {fmtDeadline(p.deadline_at)} · {PROCEDURE_STATUS_LABEL[p.status] ?? p.status}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </div>
    </form>
  );
}
