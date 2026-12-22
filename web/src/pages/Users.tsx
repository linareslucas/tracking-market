import { FormEvent, useEffect, useState } from "react";
import { useMe } from "../App";
import { api, ManagedUser } from "../api";
import Icon from "../components/Icon";
import { fmtDate } from "../format";

function state(u: ManagedUser): [string, string] {
  if (!u.is_active) return ["Désactivé", "chip chip-off"];
  if (!u.pending) return ["Actif", "chip chip-cool"];
  const expired = u.invitation_expires_at !== null && new Date(u.invitation_expires_at) < new Date();
  return expired ? ["Invitation expirée", "chip chip-hot"] : ["Invitation envoyée", "chip chip-warm"];
}

export default function UsersPage() {
  const { me } = useMe();
  const [users, setUsers] = useState<ManagedUser[] | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [admin, setAdmin] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const load = () => api<ManagedUser[]>("/api/admin/users").then(setUsers);
  useEffect(() => {
    document.title = "Utilisateurs — Tracking Market";
    load().catch((e) => setMessage({ ok: false, text: e.message }));
  }, []);

  const run = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setMessage(null);
    try {
      await action();
      await load();
      setMessage({ ok: true, text: done });
      return true;
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const invite = async (e: FormEvent) => {
    e.preventDefault();
    const ok = await run(() => api("/api/admin/users", { method: "POST", body: { name, email, is_admin: admin } }), `Invitation envoyée à ${email}.`);
    if (ok) { setName(""); setEmail(""); setAdmin(false); }
  };
  const resend = (u: ManagedUser) => {
    if (!u.pending && !window.confirm(`Envoyer un mot de passe temporaire à ${u.name} ? Son mot de passe actuel ne fonctionnera plus.`)) return;
    void run(() => api(`/api/admin/users/${u.id}/invitation`, { method: "POST" }), `Nouveau mot de passe temporaire envoyé à ${u.email}.`);
  };
  const change = (u: ManagedUser, body: Partial<ManagedUser>, done: string) =>
    void run(() => api(`/api/admin/users/${u.id}`, { method: "PATCH", body }), done);

  return (
    <>
      <div className="page-head"><h1>L'équipe <em>et ses accès</em></h1><p>Invitez vos collègues : ils reçoivent un mot de passe temporaire par e-mail.</p></div>
      <form className="panel invite" onSubmit={invite}>
        <div><label htmlFor="u-name">Prénom et nom</label><input id="u-name" className="wide" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} required /></div>
        <div><label htmlFor="u-email">E-mail</label><input id="u-email" className="wide" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required /></div>
        <label className="switch"><input type="checkbox" checked={admin} onChange={(e) => setAdmin(e.target.checked)} /><span>Administrateur</span></label>
        <button className="primary" type="submit" disabled={busy}><Icon name="mail" />Envoyer l'invitation</button>
      </form>
      <div aria-live="polite">{message && <div className={message.ok ? "ok-box" : "error"} style={{ marginTop: 16 }}>{message.text}</div>}</div>
      <div className="cards users">
        {users?.map((u) => {
          const [label, cls] = state(u);
          return (
            <article className="card-row" key={u.id}>
              <span className="avatar">{u.name.trim().charAt(0).toUpperCase()}</span>
              <div className="card-main">
                <h3>{u.name}{u.id === me.id && <span className="muted"> (vous)</span>}</h3>
                <div className="muted">{u.email}</div>
                <div className="chips" style={{ marginTop: 8 }}>
                  <span className={cls}>{label}</span>
                  {u.is_admin && <span className="chip chip-word">Administrateur</span>}
                  <span className="small faint">{u.last_login_at ? `Dernière connexion le ${fmtDate(u.last_login_at)}` : "Jamais connecté"}</span>
                </div>
              </div>
              {u.id !== me.id && (
                <div className="row user-actions">
                  {u.is_active && <button disabled={busy} onClick={() => resend(u)}>{u.pending ? "Renvoyer l'invitation" : "Réinitialiser le mot de passe"}</button>}
                  {u.is_active && <button disabled={busy} onClick={() => change(u, { is_admin: !u.is_admin }, "Rôle modifié.")}>{u.is_admin ? "Retirer les droits d'admin" : "Rendre administrateur"}</button>}
                  <button className={u.is_active ? "danger" : ""} disabled={busy}
                          onClick={() => change(u, { is_active: !u.is_active }, u.is_active ? "Compte désactivé." : "Compte réactivé.")}>
                    {u.is_active ? "Désactiver" : "Réactiver"}
                  </button>
                </div>
              )}
            </article>
          );
        })}
      </div>
    </>
  );
}
