import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, Me } from "../api";
import { useMe } from "../App";
import { WEEKDAYS } from "../format";

export default function SettingsPage() {
  const { me, setMe } = useMe();
  const [enabled, setEnabled] = useState(me.digest_enabled);
  const [days, setDays] = useState<number[]>(me.digest_days);
  const [hour, setHour] = useState(me.digest_hour);
  const [prefMsg, setPrefMsg] = useState<string | null>(null);

  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [pwMsg, setPwMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    document.title = "Paramètres — Tracking Market";
  }, []);

  const savePrefs = async (e: FormEvent) => {
    e.preventDefault();
    const updated = await api<Me>("/api/auth/me/preferences", {
      method: "PUT",
      body: { digest_enabled: enabled, digest_days: days, digest_hour: hour },
    });
    setMe(updated);
    setPrefMsg("Préférences enregistrées.");
  };

  const savePassword = async (e: FormEvent) => {
    e.preventDefault();
    if (next !== confirm) return setPwMsg({ ok: false, text: "Les deux mots de passe ne correspondent pas." });
    try {
      await api("/api/auth/me/password", { method: "PUT", body: { current_password: current, new_password: next } });
      setPwMsg({ ok: true, text: "Mot de passe changé. Vos autres sessions ont été déconnectées." });
      setCurrent(""); setNext(""); setConfirm("");
    } catch (err) {
      setPwMsg({ ok: false, text: (err as Error).message });
    }
  };

  return (
    <>
    <div className="page-head"><h1>Mes <em>paramètres</em></h1><p>{me.name} · {me.email}</p></div>
    <div className="grid2 even">
      <form className="panel" onSubmit={savePrefs}>
        <h2 style={{ marginTop: 0 }}>E-mail du matin</h2>
        <label className="switch">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> <span>Recevoir les nouveaux marchés par e-mail</span>
        </label>
        <label>Jours d'envoi</label>
        <div className="row">
          {WEEKDAYS.map(([n, label]) => (
            <label key={n} className="day">
              <input type="checkbox" checked={days.includes(n)}
                     onChange={(e) => setDays(e.target.checked ? [...days, n].sort() : days.filter((d) => d !== n))} />
              <span>{label}</span>
            </label>
          ))}
        </div>
        <label htmlFor="hour">Heure d'envoi (heure de Paris)</label>
        <select id="hour" value={hour} onChange={(e) => setHour(Number(e.target.value))}>
          {Array.from({ length: 18 }, (_, i) => i + 5).map((h) => <option key={h} value={h}>{h} h</option>)}
        </select>
        <div className="field-hint">Le digest reprend les nouveaux avis de vos recherches et des recherches partagées de l'équipe.</div>
        <div style={{ marginTop: 14 }}><button className="primary" type="submit">Enregistrer</button></div>
        {prefMsg && <div className="small" style={{ color: "var(--ok)", marginTop: 8 }}>{prefMsg}</div>}
      </form>

      <form className="panel" onSubmit={savePassword}>
        <h2 style={{ marginTop: 0 }}>Mot de passe</h2>
        <label htmlFor="cur">Mot de passe actuel</label>
        <input id="cur" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required style={{ width: "100%" }} />
        <label htmlFor="new">Nouveau mot de passe (12 caractères minimum)</label>
        <input id="new" type="password" autoComplete="new-password" minLength={12} value={next} onChange={(e) => setNext(e.target.value)} required style={{ width: "100%" }} />
        <label htmlFor="conf">Confirmer</label>
        <input id="conf" type="password" autoComplete="new-password" minLength={12} value={confirm} onChange={(e) => setConfirm(e.target.value)} required style={{ width: "100%" }} />
        <div style={{ marginTop: 14 }}><button type="submit">Changer le mot de passe</button></div>
        {pwMsg && <div className="small" style={{ color: pwMsg.ok ? "var(--ok)" : "var(--danger)", marginTop: 8 }}>{pwMsg.text}</div>}
      </form>
    </div>
    {me.is_admin && <p style={{ marginTop: 20 }}><Link className="btn" to="/utilisateurs">Gérer les utilisateurs</Link></p>}
    </>
  );
}
