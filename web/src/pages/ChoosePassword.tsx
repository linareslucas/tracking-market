import { FormEvent, useEffect, useState } from "react";
import { useMe } from "../App";
import { api } from "../api";
import Logo from "../components/Logo";
import Shapes from "../components/Shapes";

/** First login with the temporary password of an invitation. */
export default function ChoosePassword() {
  const { me, setMe } = useMe();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { document.title = "Choisir mon mot de passe — Tracking Market"; }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (next !== confirm) return setError("Les deux mots de passe ne correspondent pas.");
    setBusy(true);
    setError(null);
    try {
      await api("/api/auth/me/password", { method: "PUT", body: { current_password: current, new_password: next } });
      setMe({ ...me, must_change_password: false });
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <aside><Shapes /><p>Bienvenue dans <em>l'équipe</em>.</p></aside>
      <div className="login">
        <Logo size={44} />
        <h1>Choisissez votre mot de passe</h1>
        <p className="muted">Bonjour {me.name.split(" ")[0]}. Il remplace le mot de passe temporaire reçu par e-mail.</p>
        <form onSubmit={submit}>
          <label htmlFor="cur">Mot de passe temporaire</label>
          <input id="cur" className="wide" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required autoFocus />
          <label htmlFor="new">Nouveau mot de passe <span className="opt">(12 caractères minimum)</span></label>
          <input id="new" className="wide" type="password" autoComplete="new-password" minLength={12} value={next} onChange={(e) => setNext(e.target.value)} required />
          <label htmlFor="conf">Confirmer</label>
          <input id="conf" className="wide" type="password" autoComplete="new-password" minLength={12} value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
          {error && <div className="error" role="alert">{error}</div>}
          <div style={{ marginTop: 16 }}><button className="primary" type="submit" disabled={busy}>Enregistrer et continuer</button></div>
        </form>
      </div>
    </div>
  );
}
