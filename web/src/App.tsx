import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, Me, setUnauthorizedHandler } from "./api";
import LoginPage from "./pages/Login";
import SearchesPage from "./pages/Searches";
import SearchEditor from "./pages/SearchEditor";
import ProcedurePage from "./pages/Procedure";
import PipelinePage from "./pages/Pipeline";
import DashboardPage from "./pages/Dashboard";
import SettingsPage from "./pages/Settings";

interface AuthCtx {
  me: Me;
  setMe: (me: Me) => void;
}
const Ctx = createContext<AuthCtx | null>(null);
export function useMe(): AuthCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useMe outside of the authenticated app");
  return ctx;
}

export default function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const navigate = useNavigate();
  const location = useLocation();

  const goLogin = useCallback(() => {
    setMe(null);
    if (location.pathname !== "/connexion") {
      navigate(`/connexion?suite=${encodeURIComponent(location.pathname + location.search)}`);
    }
  }, [location.pathname, location.search, navigate]);

  useEffect(() => setUnauthorizedHandler(goLogin), [goLogin]);
  useEffect(() => {
    api<Me>("/api/auth/me").then(setMe).catch(() => setMe(null));
  }, []);

  if (me === undefined) return <main className="muted">Chargement…</main>;

  return (
    <Routes>
      <Route path="/connexion" element={<LoginPage onLogin={setMe} />} />
      <Route
        path="*"
        element={
          me === null ? (
            <Navigate to={`/connexion?suite=${encodeURIComponent(location.pathname + location.search)}`} replace />
          ) : (
            <Ctx.Provider value={{ me, setMe }}>
              <Shell />
            </Ctx.Provider>
          )
        }
      />
    </Routes>
  );
}

function Shell() {
  const { me } = useMe();
  const navigate = useNavigate();
  const logout = async () => {
    await api("/api/auth/logout", { method: "POST" });
    navigate("/connexion");
    window.location.reload();
  };
  return (
    <>
      <header className="topbar">
        <NavLink to="/" className="brand">Veille marchés</NavLink>
        <nav>
          <NavLink to="/recherches">Recherches</NavLink>
          <NavLink to="/pipeline">Pipeline</NavLink>
          <NavLink to="/tableau-de-bord">Tableau de bord</NavLink>
          <NavLink to="/parametres">Paramètres</NavLink>
        </nav>
        <div className="user">
          <span>{me.name}</span>
          <button onClick={logout}>Déconnexion</button>
        </div>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Navigate to="/recherches" replace />} />
          <Route path="/recherches" element={<SearchesPage />} />
          <Route path="/recherches/nouvelle" element={<SearchEditor />} />
          <Route path="/recherches/:searchId" element={<SearchesPage />} />
          <Route path="/recherches/:searchId/modifier" element={<SearchEditor />} />
          <Route path="/procedures/:procedureId" element={<ProcedurePage />} />
          <Route path="/pipeline" element={<PipelinePage />} />
          <Route path="/tableau-de-bord" element={<DashboardPage />} />
          <Route path="/parametres" element={<SettingsPage />} />
          <Route path="*" element={<p>Page introuvable. <NavLink to="/">Retour</NavLink></p>} />
        </Routes>
      </main>
      <footer className="small faint" style={{ textAlign: "center", padding: "16px" }}>
        Sources : BOAMP (DILA), TED (Office des publications de l'UE), DECP, SIRENE — licences ouvertes.
        Résumés et scores générés par IA, à vérifier dans l'avis d'origine. Données utilisées pour la veille
        uniquement ; aucune revente ni profilage (RGPD).
      </footer>
    </>
  );
}
