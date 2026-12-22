import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Link, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, Me, setUnauthorizedHandler } from "./api";
import Icon, { IconName } from "./components/Icon";
import Logo from "./components/Logo";
import ExplorePage from "./pages/Explore";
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

const NAV: [string, IconName, string, string][] = [
  ["/", "search", "Explorer", "Explorer"],
  ["/recherches", "target", "Mes recherches", "Recherches"],
  ["/pipeline", "columns", "Pipeline", "Pipeline"],
  ["/tableau-de-bord", "chart", "Tableau de bord", "Sources"],
];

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
        <Link to="/" className="brand" aria-label="Tracking Market, accueil"><Logo size={32} /></Link>
        <nav aria-label="Navigation principale">
          {NAV.map(([to, icon, label, short]) => (
            <NavLink key={to} to={to} end={to === "/"}>
              <Icon name={icon} /><span className="nav-long">{label}</span><span className="nav-short">{short}</span>
            </NavLink>
          ))}
        </nav>
        <div className="user">
          <NavLink to="/parametres" title="Paramètres" aria-label={`Paramètres de ${me.name}`}>
            <span className="avatar">{me.name.trim().charAt(0).toUpperCase()}</span>
          </NavLink>
          <button className="icon" onClick={logout} title="Se déconnecter" aria-label="Se déconnecter"><Icon name="logout" /></button>
        </div>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<ExplorePage />} />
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
      <footer>
        Sources : BOAMP (DILA), TED (Office des publications de l'UE), DECP, SIRENE — licences ouvertes.
        Résumés et scores générés par IA, à vérifier dans l'avis d'origine. Données utilisées pour la veille
        uniquement ; aucune revente ni profilage (RGPD).
      </footer>
    </>
  );
}
