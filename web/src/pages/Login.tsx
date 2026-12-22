import { FormEvent, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, Me } from "../api";
import Logo from "../components/Logo";
import Shapes from "../components/Shapes";

export default function LoginPage({ onLogin }: { onLogin: (me: Me) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [params] = useSearchParams();
  const navigate = useNavigate();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const me = await api<Me>("/api/auth/login", { method: "POST", body: { email, password } });
      onLogin(me);
      const next = params.get("suite");
      // A plain login opens on the choice of the day; a deep link (e-mail) is honoured.
      navigate(next && next !== "/" && next.startsWith("/") && !next.startsWith("//") ? next : "/selection");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
     <aside><Shapes /><p>Les marchés publics qui comptent, <em>chaque matin</em>.</p></aside>
     <div className="login">
      <Logo size={44} />
      <h1>Connexion</h1>
      <p className="muted">Retrouvez votre veille d'équipe.</p>
      <form onSubmit={submit}>
        <label htmlFor="email">E-mail</label>
        <input id="email" type="email" autoComplete="username" value={email}
               onChange={(e) => setEmail(e.target.value)} required style={{ width: "100%" }} autoFocus />
        <label htmlFor="password">Mot de passe</label>
        <input id="password" type="password" autoComplete="current-password" value={password}
               onChange={(e) => setPassword(e.target.value)} required style={{ width: "100%" }} />
        {error && <div className="error">{error}</div>}
        <div style={{ marginTop: 14 }}>
          <button className="primary" type="submit" disabled={busy}>
            {busy ? "Connexion…" : "Se connecter"}
          </button>
        </div>
      </form>
      <p className="small faint" style={{ marginTop: 16 }}>
        Mot de passe oublié : demandez à l'administrateur de le réinitialiser.
      </p>
     </div>
    </div>
  );
}
