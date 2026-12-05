import { useEffect, useRef, useState } from "react";
import { CircleMarker, MapContainer, Polyline, Popup, TileLayer, useMap } from "react-leaflet";
import "leaflet/dist/leaflet.css";

async function trackingApi(id, options = {}) {
  const response = await fetch(`/api/tracking/${id.split("/").map(encodeURIComponent).join("/")}`, {
    credentials: "same-origin", cache: "no-store", ...options,
    headers: { "X-RouteWise-Request": "1", "Content-Type": "application/json" },
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Suivi indisponible");
  return data;
}

function MissionTrackingPanel({ role, orders, config }) {
  const [selected, setSelected] = useState("");
  const [sharing, setSharing] = useState(false);
  const [simulation, setSimulation] = useState(false);
  const [position, setPosition] = useState(null);
  const [eta, setEta] = useState(null);
  const [error, setError] = useState("");
  const [now, setNow] = useState(() => Date.now());
  const pending = useRef(Promise.resolve());
  const active = orders.filter((order) => order.status === "in_transit");
  const id = active.some((order) => order.id === selected) ? selected : active[0]?.id;
  const selectedOrder = active.find((order) => order.id === id);
  const driver = role === "chauffeur";
  const sharingCurrent = sharing && selected === id;

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!id || simulation) return;
    let cancelled = false;
    let timer;
    const controller = new AbortController();
    async function poll(initial = false) {
      if (initial || !document.hidden) {
        try {
          const data = await trackingApi(id, { signal: controller.signal });
          if (!cancelled) {
            setPosition(data.position ? { ...data.position, orderId: id } : null); setEta(data.eta); setError("");
            if (data.status !== "in_transit") setSharing(false);
          }
        } catch (err) {
          if (!cancelled) { setPosition(null); setError(err.message); }
        }
      }
      if (!cancelled) timer = window.setTimeout(poll, config.poll_interval_seconds * 1000);
    }
    void poll(true);
    return () => { cancelled = true; controller.abort(); window.clearTimeout(timer); };
  }, [id, simulation, config.poll_interval_seconds]);

  useEffect(() => {
    if (!driver || !sharingCurrent || !id || simulation) return;
    let stopped = false;
    let timer;
    function sample(initial = false) {
      if (stopped) return;
      if (!initial && document.hidden) { timer = window.setTimeout(sample, config.publish_interval_seconds * 1000); return; }
      // Bounded single fixes, not watchPosition: one request at a time, 10 s
      // timeout, no cached fix. Cleanup clears the timer and ignores late callbacks;
      // getCurrentPosition has no cancellation API; no persistent watch is created,
      // so there is no watchPosition subscription to release with clearWatch.
      navigator.geolocation.getCurrentPosition((fix) => {
        if (stopped) return;
        pending.current = pending.current.catch(() => {}).then(async () => {
          if (stopped) return;
          await trackingApi(id, { method: "PUT", body: JSON.stringify({
            latitude: fix.coords.latitude, longitude: fix.coords.longitude,
            accuracy: fix.coords.accuracy, captured_at: new Date(fix.timestamp).toISOString(), consent: true,
          }) });
          if (!stopped) { setError(""); timer = window.setTimeout(sample, config.publish_interval_seconds * 1000); }
        }).catch((err) => { if (!stopped) { setError(err.message); setSharing(false); } });
      }, (err) => {
        if (!stopped) { setError(`GPS indisponible : ${err.message}`); setSharing(false); }
      }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 });
    }
    sample(true);
    return () => {
      stopped = true; window.clearTimeout(timer);
      // Revoke after any in-flight publication, including on unmount.
      pending.current = pending.current.catch(() => {}).then(() => trackingApi(id, { method: "DELETE", keepalive: true }))
        .catch(() => { /* Offline: the configured server TTL still hides the fix. */ });
    };
  }, [driver, sharingCurrent, id, simulation, config.publish_interval_seconds]);

  const fresh = position && position.orderId === id && new Date(position.expires_at).getTime() > now;
  const mapPosition = fresh ? position : simulation ? { latitude: 33.573, longitude: -7.590 } : null;
  const visibleEta = fresh ? eta : null;
  const mapStops = visibleEta
    ? role === "client" ? (visibleEta.stop ? [visibleEta.stop] : []) : [...(visibleEta.stops || [])]
    : [];
  if (selectedOrder && !mapStops.some((stop) => stop.order_id === id)) {
    mapStops.push({
      order_id: id,
      city: selectedOrder.city,
      latitude: selectedOrder.latitude,
      longitude: selectedOrder.longitude,
    });
  }
  return <section className="panel"><h3>Localisation de la mission</h3>
    <p>Dernière position uniquement, visible au responsable et au client concerné pendant la livraison. Expiration : {config.ttl_seconds} s. Actualisation : {config.poll_interval_seconds} s.</p>
    <label>Mission <select value={id || ""} disabled={sharingCurrent} onChange={(event) => { setSharing(false); setSelected(event.target.value); setPosition(null); setEta(null); }}>
      {active.map((order) => <option key={order.id} value={order.id}>{order.city || order.id} · {order.id}</option>)}
    </select></label>
    {!id && <p>Aucune mission en livraison.</p>}
    {driver && <><p>En activant ma localisation, je consens à partager mon GPS pour cette mission et les arrêts de sa tournée.</p>
      <button type="button" disabled={!id || simulation} onClick={() => {
        if (!sharingCurrent && (!window.isSecureContext || !navigator.geolocation)) { setError("Le GPS exige HTTPS (ou localhost) et un navigateur compatible."); return; }
        setSelected(id); setSharing(!sharingCurrent);
      }}>{sharingCurrent ? "Arrêter ma localisation" : "Activer ma localisation"}</button>
      <p>Arrêtez pour effacer la position. En cas de coupure réseau, elle expire sous {config.ttl_seconds} s. Le partage cesse à la fermeture de cet espace ; aucun redémarrage automatique.</p>
      <p>Un relevé GPS ponctuel, limité à 10 s, est demandé toutes les {config.publish_interval_seconds} s après chaque envoi. Les relevés sont suspendus lorsque cet onglet est masqué.</p></>}
    <label><input type="checkbox" checked={simulation} disabled={sharingCurrent} onChange={(event) => { setSharing(false); setSimulation(event.target.checked); setPosition(null); }} /> Simulation locale (aucun GPS, aucun envoi)</label>
    {simulation ? <p role="status">SIMULATION — point fictif : 33.573, −7.590. Ce point ne représente aucun chauffeur.</p>
      : id && fresh ? <p role="status">GPS : {position.latitude.toFixed(5)}, {position.longitude.toFixed(5)} · précision ±{Math.round(position.accuracy)} m · relevé {new Date(position.captured_at).toLocaleTimeString("fr-MA")}</p>
        : <p role="status">Position absente ou expirée.</p>}
    {id && <TrackingMap position={mapPosition} stops={mapStops}
      geometry={driver ? visibleEta?.geometry : null} simulation={simulation} client={role === "client"} />}
    {!simulation && fresh && eta && <EtaDetails eta={eta} client={role === "client"} />}
    {error && <p role="alert">{error}</p>}
  </section>;
}

function time(value) {
  return value ? new Date(value).toLocaleString("fr-MA", { timeZone: "Africa/Casablanca" }) : "Indisponible";
}

function EtaDetails({ eta, client = false, responsable = false }) {
  const stops = client ? (eta.stop ? [eta.stop] : []) : eta.stops || [];
  return <div>
    {responsable && eta.replan_recommended && <p role="status"><a href="#replanning">Retard significatif — proposition requise</a></p>}
    <p>Durées : {eta.source || "indisponibles"}. Position : {eta.position_source || "absente"}.
      {" "}Créneaux appliqués à la fin du service ; estimation sans trafic en direct.</p>
    {eta.warning && <p role="status">{eta.warning}</p>}
    {!client && <p>Progression : {eta.completed}/{eta.total} livraisons terminées · {eta.remaining} arrêt(s) restant(s).
      {" "}Fin du dernier arrêt : {time(eta.last_stop_completion_at)}.</p>}
    {stops.length > 0 && <div className="table-wrapper"><table><thead><tr>
      <th>Arrêt</th><th>Arrivée</th><th>Attente / service</th><th>Fin prévue</th><th>Retard créneau</th>{!client && <th>Retard planning</th>}
    </tr></thead><tbody>{stops.map((stop) => <tr key={stop.order_id}>
      <td>{client ? "Votre livraison" : `${stop.sequence} · ${stop.city || stop.order_id}`}</td>
      <td>{time(stop.arrival_at)}</td><td>{stop.waiting_minutes} / {stop.service_minutes} min</td>
      <td>{time(stop.completion_at)}</td><td>{stop.late_minutes} min</td>
      {!client && <td>{stop.schedule_delay_minutes == null ? "Sans référence planning" : `${stop.schedule_delay_minutes} min`}</td>}
    </tr>)}</tbody></table></div>}
  </div>;
}

function FitTracking({ points }) {
  const map = useMap();
  const bounds = JSON.stringify(points);
  useEffect(() => {
    const coordinates = JSON.parse(bounds);
    if (coordinates.length === 1) map.setView(coordinates[0], 14);
    else if (coordinates.length) map.fitBounds(coordinates, { padding: [30, 30], maxZoom: 14 });
  }, [map, bounds]);
  return null;
}

function TrackingMap({ position, stops, geometry, simulation, client }) {
  const current = position && Number.isFinite(position.latitude) && Number.isFinite(position.longitude)
    && Math.abs(position.latitude) <= 90 && Math.abs(position.longitude) <= 180
    ? [position.latitude, position.longitude] : null;
  const destinations = stops.map((stop) => ({
    stop,
    point: Number.isFinite(stop.latitude) && Number.isFinite(stop.longitude)
      && Math.abs(stop.latitude) <= 90 && Math.abs(stop.longitude) <= 180
      ? [stop.latitude, stop.longitude] : null,
  })).filter((item) => item.point);
  const line = !client && geometry?.type === "LineString" && Array.isArray(geometry.coordinates)
    ? geometry.coordinates.map((coordinate) => {
      if (!Array.isArray(coordinate)) return null;
      const [longitude, latitude] = coordinate;
      return Number.isFinite(latitude) && Number.isFinite(longitude)
        && Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180
        ? [latitude, longitude] : null;
    }).filter(Boolean)
    : [];
  const points = [current, ...destinations.map((item) => item.point), ...line].filter(Boolean);
  if (!points.length) return null;
  return <div className="map-panel">
    <h4>Carte de la livraison</h4>
    {client && <p className="muted">Seuls votre destination et, si disponible, le véhicule sont affichés.</p>}
    {!client && line.length < 2 && <p className="muted">Le tracé routier de la tournée n’est pas encore disponible.</p>}
    <MapContainer center={points[0]} zoom={11} scrollWheelZoom={false}>
      <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      <FitTracking points={points} />
      {line.length >= 2 && <Polyline positions={line}
        pathOptions={{ color: "#2563eb", dashArray: simulation ? "8 6" : undefined }} />}
      {current && <CircleMarker center={current} radius={9}
        pathOptions={{ color: simulation ? "#b45309" : "#2563eb" }}>
        <Popup>{simulation ? "Position simulée" : "Dernière position du véhicule"}</Popup>
      </CircleMarker>}
      {destinations.map(({ stop, point }, index) => <CircleMarker key={stop.order_id || index}
        center={point} radius={6} pathOptions={{ color: "#15803d" }}>
        <Popup>{client ? "Votre livraison" : `Arrêt ${stop.sequence || index + 1} · ${stop.city || "Livraison"}`}</Popup>
      </CircleMarker>)}
    </MapContainer>
  </div>;
}

function FleetTrackingPanel({ orders, config }) {
  const [simulation, setSimulation] = useState(false);
  const [scenario, setScenario] = useState("scenario-demo");
  const [snapshot, setSnapshot] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [form, setForm] = useState({ orderId: "", latitude: "33.573", longitude: "-7.590" });
  const active = orders.filter((order) => order.status === "in_transit");
  const orderId = active.some((order) => order.id === form.orderId) ? form.orderId : active[0]?.id;
  const mode = simulation ? "simulation" : "gps";

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer;
    const controller = new AbortController();
    async function poll(initial = false) {
      if (initial || !document.hidden) {
        try {
          const query = new URLSearchParams({ source: mode, ...(simulation ? { scenario_id: scenario } : {}) });
          // The query is built separately; the API helper encodes path segments only.
          const response = await fetch(`/api/tracking/fleet/overview?${query}`, {
            credentials: "same-origin", cache: "no-store", signal: controller.signal,
          });
          const data = await response.json();
          if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Suivi flotte indisponible");
          if (!cancelled) { setSnapshot(data); setError(""); }
        } catch (err) {
          if (!cancelled) { setSnapshot(null); setError(err.message); }
        }
      }
      if (!cancelled) timer = window.setTimeout(poll, config.poll_interval_seconds * 1000);
    }
    void poll(true);
    return () => { cancelled = true; controller.abort(); window.clearTimeout(timer); };
  }, [mode, simulation, scenario, refresh, config.poll_interval_seconds]);

  async function updateScenario(event, remove = false) {
    event.preventDefault();
    if (!orderId || !scenario) return;
    setBusy(true); setError("");
    try {
      await trackingApi(`simulation/${scenario}/${orderId}`, { method: remove ? "DELETE" : "PUT",
        ...(remove ? {} : { body: JSON.stringify({ latitude: Number(form.latitude), longitude: Number(form.longitude), source: "simulation" }) }) });
      setRefresh((value) => value + 1);
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }

  const items = snapshot?.source === mode && (!simulation || snapshot.scenario_id === scenario) ? snapshot.items : [];
  const fresh = (item) => !!item.position && new Date(item.position.expires_at).getTime() > now;
  const points = items.filter(fresh).flatMap((item) => [
    [item.position.latitude, item.position.longitude],
    ...(item.eta.geometry?.coordinates || []).map(([lon, lat]) => [lat, lon]),
  ]);
  return <section className="panel"><h3>Véhicules et progression</h3>
    <p>Actualisation toutes les {config.poll_interval_seconds} s. Les positions expirées sont retirées de la carte et les ETA suspendues.</p>
    <label><input type="checkbox" checked={simulation} onChange={(event) => setSimulation(event.target.checked)} /> Scénario simulé (séparé du GPS réel)</label>
    {simulation && <form onSubmit={updateScenario}>
      <p role="status">SIMULATION — aucune position GPS modifiée. Les points du scénario expirent après {config.simulation_ttl_seconds} s.</p>
      <label>Scénario <input required maxLength={64} pattern={"[A-Za-z0-9_\\-]+"} value={scenario} onChange={(event) => setScenario(event.target.value)} /></label>
      <label>Mission <select required value={orderId || ""} onChange={(event) => setForm({ ...form, orderId: event.target.value })}>
        {active.map((order) => <option key={order.id} value={order.id}>{order.city} · {order.id}</option>)}
      </select></label>
      <label>Latitude <input required type="number" step="any" min="-90" max="90" value={form.latitude} onChange={(event) => setForm({ ...form, latitude: event.target.value })} /></label>
      <label>Longitude <input required type="number" step="any" min="-180" max="180" value={form.longitude} onChange={(event) => setForm({ ...form, longitude: event.target.value })} /></label>
      <button disabled={busy || !orderId} type="submit">Placer le véhicule simulé</button>
      <button disabled={busy || !orderId} type="button" onClick={(event) => updateScenario(event, true)}>Effacer ce point simulé</button>
    </form>}
    {error && <p role="alert">{error}</p>}
    {snapshot?.truncated && <p>Affichage limité aux 50 premières missions actives.</p>}
    <MapContainer center={[33.573, -7.590]} zoom={9} scrollWheelZoom={false} style={{ height: 380, width: "100%" }}>
      <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      <FitTracking points={points} />
      {items.filter(fresh).map((item) => <CircleMarker key={`${item.driver_id}-${item.vehicle_code}`} center={[item.position.latitude, item.position.longitude]}
        radius={9} pathOptions={{ color: simulation ? "#b45309" : "#2563eb" }}>
        <Popup>{item.vehicle_code || "Véhicule"} · {item.position.source}<br />Relevé : {time(item.position.captured_at)}</Popup>
      </CircleMarker>)}
      {items.filter(fresh).map((item) => item.eta.geometry?.type === "LineString" && <Polyline key={`line-${item.driver_id}-${item.vehicle_code}`}
        positions={item.eta.geometry.coordinates.map(([lon, lat]) => [lat, lon])}
        pathOptions={{ color: "#2563eb", dashArray: simulation || item.eta.source !== "osrm" ? "8 6" : undefined }} />)}
      {items.filter(fresh).flatMap((item) => (item.eta.stops || []).map((stop) => <CircleMarker key={`${item.driver_id}-${stop.order_id}`}
        center={[stop.latitude, stop.longitude]} radius={5} pathOptions={{ color: "#15803d" }}>
        <Popup>Arrêt {stop.sequence} · {stop.city}<br />Fin de service : {time(stop.completion_at)}</Popup>
      </CircleMarker>))}
    </MapContainer>
    {!items.length && <p>Aucun véhicule en livraison dans cette vue.</p>}
    {items.map((item) => <article key={`${item.driver_id}-${item.vehicle_code}`}>
      <h4>{item.vehicle_code || "Véhicule sans code"} · {mode === "simulation" ? "SIMULATION" : "GPS"}</h4>
      {!fresh(item) ? <><p role="status">Position absente ou périmée (stale) — aucune ETA exploitable.</p>
        <p>Progression : {item.eta.completed}/{item.eta.total} livraisons terminées · {item.eta.remaining} arrêt(s) restant(s).</p></>
        : <><p>Relevé : {time(item.position.captured_at)} · âge : {Math.max(0, Math.floor((now - new Date(item.position.captured_at).getTime()) / 1000))} s.</p>
          <EtaDetails eta={item.eta} responsable /></>}
    </article>)}
  </section>;
}

export default function TrackingPanel({ role = "responsable", orders = [] }) {
  const [config, setConfig] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    void trackingApi("settings/config", { signal: controller.signal })
      .then(setConfig).catch((err) => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, []);
  if (!config) return <section className="panel"><p role={error ? "alert" : "status"}>{error || "Chargement de la configuration du suivi…"}</p></section>;
  return role === "responsable" ? <FleetTrackingPanel orders={orders} config={config} /> : <MissionTrackingPanel role={role} orders={orders} config={config} />;
}
