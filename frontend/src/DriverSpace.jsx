import TrackingPanel from "./TrackingPanel.jsx";
import RouteMap from "./RouteMap.jsx";
import MapPanel from "./MapPanel.jsx";
import { useEffect, useRef, useState } from "react";

async function driverApi(path, options = {}) { const response = await fetch(`/api${path}`, { credentials: "same-origin", ...options }); const data = await response.json().catch(() => null); if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Action impossible pour cette mission."); return data; }
const statusLabels = { stock_reserved: "À charger", loaded: "Chargée", in_transit: "En livraison", delivered: "Livrée", incident: "Incident" };
const statusTone = { stock_reserved: "status-info", loaded: "status-info", in_transit: "status-warning", delivered: "status-success", incident: "status-danger" };
function displayDate(value) { return new Intl.DateTimeFormat("fr-MA", { dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Casablanca" }).format(new Date(value)); }

function orderDriverMissions(missions, routes) {
  const ranks = new Map();
  for (const route of routes) {
    const ids = route.order_ids?.length ? route.order_ids : route.stops.map((stop) => stop.order_id);
    for (const id of ids) if (!ranks.has(String(id))) ranks.set(String(id), ranks.size);
  }
  // Stable sort preserves the server order of missions outside published routes.
  return [...missions].sort((left, right) =>
    (ranks.get(String(left.id)) ?? Number.MAX_SAFE_INTEGER) -
    (ranks.get(String(right.id)) ?? Number.MAX_SAFE_INTEGER));
}

function incidentPayload(source, scenario) {
  if (!["gps", "simulation"].includes(source)) throw new Error("Source de position invalide.");
  const scenarioId = scenario.trim();
  if (source === "simulation" && !/^[A-Za-z0-9_-]{1,64}$/.test(scenarioId)) {
    throw new Error("Renseignez un scénario valide (1 à 64 lettres, chiffres, tirets ou underscores).");
  }
  return { kind: "breakdown", description: "Panne signalée par le chauffeur",
    position_source: source, ...(source === "simulation" ? { scenario_id: scenarioId } : {}) };
}

export default function DriverSpace({ user }) {
  const [missions, setMissions] = useState([]); const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [message, setMessage] = useState("");
  const refreshVersion = useRef(0);
  const [refreshError, setRefreshError] = useState("");
  const [routes, setRoutes] = useState([]);
  const [routeError, setRouteError] = useState("");
  const [incidentDraft, setIncidentDraft] = useState(null);
  async function loadMissions(signal) {
    const version = ++refreshVersion.current;
    const data = await driverApi("/fleet/driver/missions", { signal, cache: "no-store" });
    if (!signal?.aborted && version === refreshVersion.current) setMissions(data.items);
  }
  useEffect(() => {
    let stopped = false; let timer; let controller;
    async function poll(initial = false) {
      if (initial || !document.hidden) {
        controller = new AbortController();
        const timeout = window.setTimeout(() => controller.abort(), 10000);
        try { await loadMissions(controller.signal); if (!stopped) setRefreshError(""); }
        catch (err) { if (!stopped) setRefreshError(err.name === "AbortError" ? "Actualisation des missions : délai dépassé." : err.message); }
        finally { window.clearTimeout(timeout); }
      }
      if (!stopped) timer = window.setTimeout(poll, 25000);
    }
    timer = window.setTimeout(() => poll(true), 0);
    return () => { stopped = true; window.clearTimeout(timer); controller?.abort(); };
  }, []);
  useEffect(() => {
    let stopped = false; let timer; let controller;
    async function pollRoutes(initial = false) {
      if (initial || !document.hidden) {
        controller = new AbortController();
        const timeout = window.setTimeout(() => controller.abort(), 10000);
        try {
          const data = await driverApi("/routes/driver/current", { signal: controller.signal, cache: "no-store" });
          if (!stopped) {
            setRoutes(data.items.map((route) => {
              const ranks = new Map((route.order_ids || []).map((id, index) => [String(id), index]));
              const stops = [...(route.stops || [])].sort((left, right) =>
                (left.sequence ?? ranks.get(String(left.order_id)) ?? Number.MAX_SAFE_INTEGER) -
                (right.sequence ?? ranks.get(String(right.order_id)) ?? Number.MAX_SAFE_INTEGER));
              return { ...route, id: route.id ?? route._id, stops };
            }));
            setRouteError("");
          }
        } catch (err) {
          if (!stopped) setRouteError(err.name === "AbortError" ? "Actualisation du trajet : délai dépassé. Le dernier plan reçu reste affiché." : `Trajet non actualisé : ${err.message}`);
        } finally { window.clearTimeout(timeout); }
      }
      if (!stopped) timer = window.setTimeout(pollRoutes, 30000);
    }
    timer = window.setTimeout(() => pollRoutes(true), 0);
    return () => { stopped = true; window.clearTimeout(timer); controller?.abort(); };
  }, []);
  async function transition(orderId, action) { setBusy(true); setError(""); setMessage(""); try { await driverApi(`/orders/${encodeURIComponent(orderId)}/${action}`, { method: "POST", headers: { "X-RouteWise-Request": "1" } }); setMessage("Mission actualisée."); await loadMissions(); } catch (err) { setError(err.message); } finally { setBusy(false); } }
  async function reportIncident(event) {
    event.preventDefault();
    if (busy || !incidentDraft) return;
    setError(""); setMessage("");
    try {
      const payload = incidentPayload(incidentDraft.position_source, incidentDraft.scenario_id);
      if (!missions.some((mission) => mission.id === incidentDraft.orderId && ["loaded", "in_transit"].includes(mission.status))) {
        throw new Error("Cette mission ne permet plus de signaler une panne.");
      }
      setBusy(true);
      await driverApi(`/fleet/driver/missions/${encodeURIComponent(incidentDraft.orderId)}/incident`, {
        method: "POST", headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" }, body: JSON.stringify(payload),
      });
      setIncidentDraft(null); setMessage("Incident signalé au responsable."); await loadMissions();
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  const orderedMissions = orderDriverMissions(missions, routes);
  const nextMission = orderedMissions.find((mission) => ["stock_reserved", "loaded", "in_transit", "incident"].includes(mission.status));
  return <section className="driver-space"><div className="section-heading"><div><p className="eyebrow">ESPACE CHAUFFEUR</p><h2>Mes missions</h2><p className="muted">{user.email} · seules vos missions sont affichées.</p></div><span className="pill pill-blue">{missions.length} mission(s)</span></div>{error && <p className="error" role="alert">{error}</p>}{message && <p className="success" role="status">{message}</p>}
    {refreshError && <p className="error" role="alert">{refreshError}</p>}
    <TrackingPanel role="chauffeur" orders={orderedMissions} />
    {routeError && <p className="error" role="alert">{routeError}</p>}
    <RouteMap routes={routes} orders={orderedMissions} />
    {!routes.length && orderedMissions.some((mission) => ["loaded", "in_transit", "incident"].includes(mission.status)) && <>
      <p className="muted">Aucun trajet publié disponible : destinations des colis embarqués, y compris après un transfert de secours. Cette carte ne définit pas un ordre de livraison optimisé.</p>
      <MapPanel orders={orderedMissions.filter((mission) => ["loaded", "in_transit", "incident"].includes(mission.status))} />
    </>}
    <p className="muted">Trajet actualisé toutes les 30 secondes. Les missions suivent l’ordre du plan publié ; les missions hors tournée sont affichées ensuite.</p>
    {incidentDraft && <form className="panel" onSubmit={reportIncident}>
      <h3>Signaler une panne · {incidentDraft.orderId}</h3>
      <fieldset disabled={busy}>
        <label htmlFor="incident-position-source">Source de la position de panne</label>
        <select id="incident-position-source" value={incidentDraft.position_source}
          onChange={(event) => setIncidentDraft({ ...incidentDraft, position_source: event.target.value, scenario_id: "" })}>
          <option value="gps">GPS réel (par défaut)</option><option value="simulation">Simulation — scénario explicite</option>
        </select>
        {incidentDraft.position_source === "simulation" && <>
          <label htmlFor="incident-scenario">Identifiant du scénario</label>
          <input id="incident-scenario" required minLength={1} maxLength={64} pattern={"[A-Za-z0-9_\\-]+"}
            value={incidentDraft.scenario_id} onChange={(event) => setIncidentDraft({ ...incidentDraft, scenario_id: event.target.value })} />
          <p role="status">SIMULATION : la dernière position de ce scénario sera utilisée, jamais une position GPS réelle.</p>
        </>}
        <p>Le serveur recherche la dernière position fraîche du chauffeur dans la source choisie. La destination de livraison ne sert pas de position de panne.</p>
        <button type="submit">Confirmer le signalement</button>
        <button type="button" className="secondary-button" onClick={() => setIncidentDraft(null)}>Annuler</button>
      </fieldset>
    </form>}
    {nextMission && <section className="next-mission"><div><span className="eyebrow">PROCHAIN ARRÊT</span><h3>{nextMission.city}</h3><p>{nextMission.address}</p><span className={`status-badge ${statusTone[nextMission.status] || "status-neutral"}`}>{statusLabels[nextMission.status] || nextMission.status}</span></div><div className="mission-meta"><strong>{nextMission.product_code} × {nextMission.quantity}</strong><span>{displayDate(nextMission.window_start)}</span></div></section>}
    <section className="panel mission-list"><div className="section-heading"><div><h3>Feuille de route</h3><p className="muted">Les actions disponibles dépendent du statut serveur.</p></div></div><div className="mission-cards">{orderedMissions.map((mission) => <article className="mission-card" key={mission.id}><div className="mission-card-top"><strong>{mission.product_code} × {mission.quantity}</strong><span className={`status-badge ${statusTone[mission.status] || "status-neutral"}`}>{statusLabels[mission.status] || mission.status}</span></div><h3>{mission.city}</h3><p>{mission.address}</p><p className="muted">Créneau : {displayDate(mission.window_start)}</p><div className="driver-actions">{mission.status === "stock_reserved" && <button type="button" disabled={busy} onClick={() => transition(mission.id, "load")}>Charger la mission</button>}{mission.status === "loaded" && <button type="button" disabled={busy} onClick={() => transition(mission.id, "depart")}>Démarrer la tournée</button>}{mission.status === "in_transit" && <button type="button" disabled={busy} onClick={() => transition(mission.id, "deliver")}>Confirmer la livraison</button>}{(mission.status === "loaded" || mission.status === "in_transit") && <button type="button" className="secondary-button" disabled={busy} onClick={() => { setError(""); setIncidentDraft({ orderId: mission.id, position_source: "gps", scenario_id: "" }); }}>Signaler une panne</button>}</div></article>)}{missions.length === 0 && <p className="empty-state">Aucune mission attribuée pour le moment.</p>}</div></section>
  </section>;
}
