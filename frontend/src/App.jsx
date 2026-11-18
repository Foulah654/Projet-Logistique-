import { useEffect, useState } from "react";
import "./App.css";
import ClientSpace from "./ClientSpace.jsx";
import OrdersPanel from "./OrdersPanel.jsx";
import DriverSpace from "./DriverSpace.jsx";
import MapPanel from "./MapPanel.jsx";
import DriverManagement from "./DriverManagement.jsx";
import MissionAssignment from "./MissionAssignment.jsx";
import RoutingPanel from "./RoutingPanel.jsx";
import TrackingPanel from "./TrackingPanel.jsx";
import ReplanPanel from "./ReplanPanel.jsx";
import RescuePanel from "./RescuePanel.jsx";
import NotificationPanel from "./NotificationPanel.jsx";

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, { credentials: "same-origin", ...options });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const message = typeof data?.detail === "string" ? data.detail : `La requête a échoué (${response.status}).`;
    throw new Error(message);
  }
  return data;
}

function BrandMark() { return <span className="brand-mark" aria-hidden="true">RW</span>; }
function UserAvatar({ user }) { return <span className="avatar" aria-hidden="true">{(user.name || user.email || "R").slice(0, 1).toUpperCase()}</span>; }
function roleLabel(role) { return { responsable: "Responsable", client: "Client", chauffeur: "Chauffeur" }[role] || role; }

export default function App() {
  const [user, setUser] = useState(null);
  const [summary, setSummary] = useState(null);
  const [depots, setDepots] = useState([]);
  const [stocks, setStocks] = useState([]);
  const [vehicles, setVehicles] = useState([]);
  const [orders, setOrders] = useState([]);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [registerMode, setRegisterMode] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [initializing, setInitializing] = useState(true);

  async function loadDashboard() {
    const [summaryData, depotsData, stocksData, vehiclesData, ordersData] = await Promise.all([api("/dashboard/summary"), api("/dashboard/depots"), api("/dashboard/stocks"), api("/fleet/vehicles"), api("/dashboard/orders")]);
    setSummary(summaryData); setDepots(depotsData.items); setStocks(stocksData.items); setVehicles(vehiclesData.items); setOrders(ordersData.items);
  }

  useEffect(() => {
    async function restoreSession() {
      try {
        const response = await fetch("/api/auth/me", { credentials: "same-origin" });
        if (response.status === 401) return;
        if (!response.ok) throw new Error("Impossible de vérifier la session.");
        const profile = await response.json(); setUser(profile);
        if (profile.role === "responsable") await loadDashboard();
      } catch (err) { setError(err.message); } finally { setInitializing(false); }
    }
    restoreSession();
  }, []);

  async function login(event) {
    event.preventDefault(); setError(""); setNotice(""); setBusy(true);
    try {
      await api("/auth/login", { method: "POST", headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" }, body: JSON.stringify({ email, password }) });
      const profile = await api("/auth/me"); setUser(profile);
      if (profile.role === "responsable") await loadDashboard();
    } catch (err) { setError(err.message); } finally { setPassword(""); setBusy(false); }
  }

  async function register(event) {
    event.preventDefault(); setError(""); setNotice(""); setBusy(true);
    try {
      await api("/auth/register", { method: "POST", headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" }, body: JSON.stringify({ name, email, password }) });
      setRegisterMode(false); setName(""); setPassword(""); setNotice("Compte client créé. Tu peux maintenant te connecter.");
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }

  async function refreshDashboard() {
    setError(""); setBusy(true);
    try { await loadDashboard(); setNotice("Tableau de bord actualisé."); } catch (err) { setError(err.message); } finally { setBusy(false); }
  }

  async function logout() {
    setError(""); setBusy(true);
    try {
      await api("/auth/logout", { method: "POST", headers: { "X-RouteWise-Request": "1" } });
      setUser(null); setSummary(null); setDepots([]); setStocks([]); setVehicles([]); setOrders([]); setPassword("");
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }

  if (initializing) return <main className="loading"><BrandMark /><span>Chargement de RouteWise…</span></main>;

  if (!user) return (
    <main className="auth-layout">
      <section className="auth-intro"><BrandMark /><p className="eyebrow">PLATEFORME LOGISTIQUE</p><h1>Orchestrez chaque livraison avec clarté.</h1><p>Stocks, tournées et missions réunis dans un espace de pilotage conçu pour les équipes terrain.</p><div className="auth-highlights"><span>Stocks synchronisés</span><span>Tournées maîtrisées</span><span>Suivi sécurisé</span></div></section>
      <section className="auth-card" aria-labelledby="auth-title"><p className="eyebrow">BIENVENUE SUR ROUTEWISE</p><h2 id="auth-title">{registerMode ? "Créer un compte client" : "Se connecter"}</h2><p className="muted">{registerMode ? "Commande et suivi depuis votre espace." : "Accédez à votre espace de travail."}</p>
        {error && <p className="error" role="alert">{error}</p>}{notice && <p className="success" role="status">{notice}</p>}
        <form onSubmit={registerMode ? register : login}>
          {registerMode && <div className="field"><label htmlFor="name">Nom complet</label><input id="name" type="text" autoComplete="name" minLength={2} maxLength={100} required value={name} onChange={(event) => setName(event.target.value)} /></div>}
          <div className="field"><label htmlFor="email">Adresse e-mail</label><input id="email" type="email" autoComplete="username" required value={email} onChange={(event) => setEmail(event.target.value)} /></div>
          <div className="field"><label htmlFor="password">Mot de passe</label><input id="password" type="password" autoComplete={registerMode ? "new-password" : "current-password"} minLength={registerMode ? 15 : undefined} maxLength={128} required value={password} onChange={(event) => setPassword(event.target.value)} /></div>
          <button type="submit" disabled={busy}>{busy ? "Traitement…" : registerMode ? "Créer mon compte" : "Ouvrir ma session"}</button>
        </form>
        <button className="link-button" type="button" onClick={() => { setRegisterMode((current) => !current); setError(""); setNotice(""); }} disabled={busy}>{registerMode ? "J’ai déjà un compte" : "Créer un compte client"}</button>
      </section>
    </main>
  );

  const isManager = user.role === "responsable";
  return <div className="app-shell">
    <aside className="sidebar"><a className="brand" href="#top"><BrandMark /><span>RouteWise</span></a><p className="sidebar-label">Espace {roleLabel(user.role)}</p><nav aria-label="Navigation principale">
      {isManager ? <><a className="nav-item active" href="#overview"><span className="nav-icon">◈</span>Vue d’ensemble</a><a className="nav-item" href="#orders"><span className="nav-icon">▤</span>Commandes</a><a className="nav-item" href="#network"><span className="nav-icon">⌂</span>Stocks & dépôts</a><a className="nav-item" href="#analysis"><span className="nav-icon">◒</span>Analyse IA</a></> : <a className="nav-item active" href="#workspace"><span className="nav-icon">◈</span>Mon espace</a>}
    <a className="nav-item" href="#routing">
  <span className="nav-icon" aria-hidden="true">↗</span>
  Tournées
</a>
    </nav><div className="sidebar-footer"><span className="status-dot" /> Système opérationnel</div></aside>
    <main className="workspace" id="top"><header className="topbar"><div><p className="eyebrow">ROUTEWISE / {roleLabel(user.role).toUpperCase()}</p><h1>{isManager ? "Vue d’ensemble" : `Espace ${roleLabel(user.role).toLowerCase()}`}</h1></div><div className="account"><UserAvatar user={user} /><div><strong>{user.name || user.email}</strong><span>{roleLabel(user.role)}</span></div><button className="icon-button" onClick={logout} disabled={busy} aria-label="Se déconnecter" title="Se déconnecter">↪</button></div></header>
      {error && <p className="error" role="alert">{error}</p>}{notice && <p className="success" role="status">{notice}</p>}
      {user.role === "client" && <div id="workspace"><ClientSpace user={user} /></div>}{user.role === "chauffeur" && <div id="workspace"><DriverSpace user={user} /></div>}
      <NotificationPanel />
      {user.role !== "responsable" && user.role !== "client" && user.role !== "chauffeur" && <section className="panel"><h2>Accès non disponible</h2><p>Ce compte ne possède pas un espace autorisé.</p></section>}
      {isManager && <><section id="overview" className="hero-strip"><div><span className="pill pill-blue">Pilotage en temps réel</span><h2>Une vue claire de votre réseau logistique.</h2><p className="muted">Suivez les ressources disponibles et les commandes à traiter depuis un même espace.</p></div><button onClick={refreshDashboard} disabled={busy}>{busy ? "Actualisation…" : "Actualiser les données"}</button></section>
        {summary && <section className="cards" aria-label="Indicateurs clés"><article className="card"><span className="kpi-label">Dépôts actifs</span><strong>{summary.depots}</strong><small>sites opérationnels</small></article><article className="card"><span className="kpi-label">Véhicules disponibles</span><strong>{summary.vehicles.available}<small> / {summary.vehicles.total}</small></strong><small>flotte totale</small></article><article className="card"><span className="kpi-label">Stock disponible</span><strong>{summary.stock.available}</strong><small>unités prêtes à réserver</small></article><article className="card"><span className="kpi-label">Commandes actives</span><strong>{summary.orders}</strong><small>dans le réseau</small></article></section>}
        <section id="network" className="content-grid"><section className="panel"><div className="section-heading"><div><p className="eyebrow">RÉSEAU</p><h2>Dépôts opérationnels</h2></div><span className="count-badge">{depots.length} sites</span></div><div className="table-wrapper"><table><thead><tr><th>Site</th><th>Ville</th><th>État</th></tr></thead><tbody>{depots.map((depot) => <tr key={depot.code}><td><strong>{depot.name}</strong><small className="table-subtitle">{depot.code}</small></td><td>{depot.city}</td><td><span className={`status-badge ${depot.active ? "status-success" : "status-neutral"}`}>{depot.active ? "Actif" : "Inactif"}</span></td></tr>)}</tbody></table></div></section><section className="panel"><div className="section-heading"><div><p className="eyebrow">INVENTAIRE</p><h2>Stocks disponibles</h2></div></div><div className="table-wrapper"><table><thead><tr><th>Dépôt</th><th>Produit</th><th>Disponible</th></tr></thead><tbody>{stocks.map((stock) => <tr key={`${stock.depot_code}-${stock.product_code}`}><td>{stock.depot_code}</td><td>{stock.product_code}</td><td><strong>{stock.available_quantity}</strong><small className="table-subtitle">{stock.reserved_quantity} réservé(s)</small></td></tr>)}{stocks.length === 0 && <tr><td colSpan={3}>Aucun stock enregistré.</td></tr>}</tbody></table></div></section></section>
        <section className="operations-grid"><MapPanel depots={depots} /><section className="panel"><div className="section-heading"><div><p className="eyebrow">FLOTTE</p><h2>Véhicules et affectations</h2></div><span className="count-badge">{vehicles.length} véhicule(s)</span></div><div className="table-wrapper"><table><thead><tr><th>Véhicule</th><th>Dépôt</th><th>Capacité</th><th>État</th></tr></thead><tbody>{vehicles.map((vehicle) => <tr key={vehicle.code}><td><strong>{vehicle.code}</strong><small className="table-subtitle">{vehicle.driver_id ? "Chauffeur affecté" : "Sans chauffeur"}</small></td><td>{vehicle.depot_code}</td><td>{vehicle.capacity}</td><td><span className={`status-badge ${vehicle.status === "available" ? "status-success" : vehicle.status === "unavailable" ? "status-danger" : "status-info"}`}>{vehicle.status === "available" ? "Disponible" : vehicle.status === "unavailable" ? "Indisponible" : "Affecté"}</span></td></tr>)}{vehicles.length === 0 && <tr><td colSpan={4}>Aucun véhicule retourné.</td></tr>}</tbody></table></div></section></section>
        <DriverManagement vehicles={vehicles} onChanged={loadDashboard} />
        <MissionAssignment
  orders={orders}
  vehicles={vehicles}
  onChanged={loadDashboard}
/>
<RoutingPanel
  orders={orders}
  vehicles={vehicles}
  onChanged={loadDashboard}
/>
<TrackingPanel role="responsable" orders={orders} />
<ReplanPanel orders={orders} onChanged={loadDashboard} />
<RescuePanel orders={orders} onChanged={loadDashboard} />
        <section className="panel incidents-panel"><div className="section-heading"><div><p className="eyebrow">SUIVI DES INCIDENTS</p><h2>Incidents à traiter</h2></div><span className={`status-badge ${orders.some((order) => order.status === "incident") ? "status-danger" : "status-success"}`}>{orders.filter((order) => order.status === "incident").length} ouvert(s)</span></div>{orders.some((order) => order.status === "incident") ? <div className="incident-list">{orders.filter((order) => order.status === "incident").map((order) => <div className="incident-row" key={order.id}><span className="incident-marker" /><div><strong>{order.city} · {order.product_code}</strong><p className="muted">{order.address}</p></div><span className="status-badge status-danger">Panne signalée</span></div>)}</div> : <p className="empty-state">Aucun incident ouvert dans les commandes retournées.</p>}</section>
        <OrdersPanel onChanged={loadDashboard} /><section id="analysis" className="panel info-panel"><div><p className="eyebrow">ANALYSE IA</p><h2>Des estimations pour mieux décider.</h2><p className="muted">Le routage utilise OSRM si configuré, avec repli explicitement simulé. Les prédictions IA restent synthétiques ; aucune estimation ne représente du trafic en direct.</p></div><span className="pill pill-amber">Données simulées</span></section>
      </>}
    </main>
  </div>;
}
