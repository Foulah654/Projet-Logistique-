import { useEffect, useRef, useState } from "react";
import RouteMap from "./RouteMap";

async function request(path, { method = "GET", signal } = {}) {
  const response = await fetch(`/api${path}`, {
    method, signal, credentials: "same-origin", cache: "no-store",
    ...(method === "POST" && { headers: { "X-RouteWise-Request": "1" } }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Requête refusée (${response.status}).`);
  return data;
}

async function requestProposal(id, positionSource, scenarioId, signal) {
  // Inclure le temps de requête rend le délai local plus prudent que celui du serveur.
  const requestedAt = Date.now();
  const params = new URLSearchParams({ position_source: positionSource });
  if (positionSource === "simulation") params.set("scenario_id", scenarioId);
  const data = await request(`/routes/${encodeURIComponent(id)}/replan?${params}`, { method: "POST", signal });
  return { data, requestedAt, receivedAt: Date.now() };
}

export default function ReplanPanel({ orders = [], onChanged }) {
  const [routes, setRoutes] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [pollError, setPollError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [proposal, setProposal] = useState(null);
  const [positionSource, setPositionSource] = useState("gps");
  const [scenarioId, setScenarioId] = useState("");
  const [now, setNow] = useState(() => Date.now());
  const mutation = useRef(null);

  useEffect(() => {
    const controller = new AbortController();
    let fetching = false;
    async function refresh() {
      if (fetching) return;
      fetching = true;
      try {
        const data = await request("/routes/active", { signal: controller.signal });
        if (!Array.isArray(data?.items)) throw new Error("Liste des tournées actives invalide.");
        if (!controller.signal.aborted) {
          setRoutes(data.items);
          setLoaded(true);
          setPollError("");
        }
      } catch (err) {
        if (!controller.signal.aborted) setPollError(err.message);
      } finally {
        fetching = false;
      }
    }
    refresh();
    const timer = window.setInterval(refresh, 30_000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [refreshKey]);

  useEffect(() => {
    if (!proposal) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [proposal]);

  useEffect(() => () => mutation.current?.abort(), []);

  async function handlePropose(route) {
    if (mutation.current) return;
    if (positionSource === "simulation" && !scenarioId.trim()) {
      setError("Indique l’identifiant du scénario de simulation.");
      return;
    }
    const controller = new AbortController();
    mutation.current = controller;
    setBusy(true);
    setProposal(null);
    setError("");
    setNotice("");
    try {
      const id = route.id ?? route._id;
      const { data, requestedAt, receivedAt } = await requestProposal(id, positionSource, scenarioId.trim(), controller.signal);
      if (!data?.plan_id || !Array.isArray(data.previous_order) || !Array.isArray(data.proposed_order)) {
        throw new Error("Proposition de replanification invalide.");
      }
      if (!controller.signal.aborted) {
        setNow(receivedAt);
        setProposal({ ...data, position_source: data.position_source ?? positionSource,
          requestedScenarioId: positionSource === "simulation" ? scenarioId.trim() : null,
          parent: route, expiresAt: requestedAt + 120_000 });
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(err.message);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
      mutation.current = null;
    }
  }

  async function approve() {
    if (mutation.current || !proposal || proposal.requires_approval !== true) return;
    if (Date.now() >= proposal.expiresAt) { setNow(Date.now()); return; }
    const controller = new AbortController();
    mutation.current = controller;
    setBusy(true);
    setError("");
    try {
      await request(`/routes/${encodeURIComponent(proposal.plan_id)}/publish`, { method: "POST", signal: controller.signal });
      if (controller.signal.aborted) return;
      setProposal(null);
      setNotice("Replanification approuvée et publiée.");
      setRefreshKey((key) => key + 1);
      try { await onChanged?.(); }
      catch { setError("Publication enregistrée, mais actualisation du tableau de bord impossible."); }
    } catch (err) {
      if (!controller.signal.aborted) setError(err.message);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
      mutation.current = null;
    }
  }

  function orderLabel(id) {
    const order = orders.find((item) => String(item.id) === String(id));
    return order ? `${id} · ${order.city ?? "Livraison"} · ${order.address ?? ""}` : String(id);
  }

  const secondsLeft = proposal ? Math.max(0, Math.ceil((proposal.expiresAt - now) / 1000)) : 0;
  return <section className="panel" id="replanning">
    <p className="eyebrow">REPLANIFICATION</p>
    <h2>Adapter une tournée active</h2>
    <p className="muted">Actualisation toutes les 30 secondes. Une proposition doit être approuvée sous deux minutes ; le serveur vérifie sa validité à la publication.</p>
    {pollError && <p className="error" role="alert">Actualisation impossible : {pollError}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="success" role="status">{notice}</p>}
    <div className="field">
      <label htmlFor="replan-position-source">Source de position</label>
      <select id="replan-position-source" value={positionSource} disabled={busy}
        onChange={(event) => { setPositionSource(event.target.value); setProposal(null); setError(""); setNotice(""); }}>
        <option value="gps">GPS (par défaut)</option>
        <option value="simulation">Simulation</option>
      </select>
    </div>
    {positionSource === "simulation" && <div className="field">
      <label htmlFor="replan-scenario-id">Identifiant du scénario de simulation</label>
      <input id="replan-scenario-id" type="text" required value={scenarioId} disabled={busy}
        aria-describedby="replan-scenario-hint"
        onChange={(event) => { setScenarioId(event.target.value); setProposal(null); setError(""); setNotice(""); }} />
      <p className="muted" id="replan-scenario-hint">Utilise l’identifiant du scénario créé dans le suivi simulé. La position utilisée provient de cette simulation.</p>
    </div>}
    {!loaded && !pollError && <p role="status">Chargement des tournées…</p>}
    {loaded && routes.length === 0 && <p>Aucune tournée active.</p>}
    <ul>
      {routes.map((route) => {
        const id = route.id ?? route._id;
        return <li key={id}>
          <strong>{route.vehicle_code ?? "Véhicule"}</strong> · {id}{" "}
          <button type="button" disabled={busy || !id || (positionSource === "simulation" && !scenarioId.trim())} onClick={() => handlePropose(route)}>Proposer une replanification</button>
        </li>;
      })}
    </ul>
    {busy && <p role="status">Traitement…</p>}
    {proposal && <div className="routing-result">
      <h3>Proposition pour {proposal.parent.vehicle_code ?? proposal.parent_route_id}</h3>
      <p>Source de position : {proposal.position_source ?? "non fournie"}</p>
      {proposal.requestedScenarioId && <p>Scénario de simulation : {proposal.requestedScenarioId}</p>}
      {/simul|synthe|synthetic/i.test(proposal.position_source ?? "") && <p>Position simulée — elle ne représente pas une position GPS réelle.</p>}
      {proposal.parent.duration_policy && proposal.parent.duration_policy !== "road" && <p>Durées IA synthétique : {proposal.parent.duration_policy === "p90" ? "P90" : "médiane"}. Ces estimations ne représentent pas le trafic réel observé.</p>}
      <h4>Ordre précédent des arrêts restants</h4>
      <ol>{proposal.previous_order.map((id, index) => <li key={`${id}-${index}`}>{orderLabel(id)}</li>)}</ol>
      <h4>Ordre proposé</h4>
      <ol>{proposal.proposed_order.map((id, index) => {
        const previous = proposal.previous_order.findIndex((value) => String(value) === String(id));
        return <li key={`${id}-${index}`}>{orderLabel(id)}{previous !== index && <strong> — {previous < 0 ? "nouvel arrêt" : `déplacé de la position ${previous + 1} à ${index + 1}`}</strong>}</li>;
      })}</ol>
      {proposal.previous_order.length === proposal.proposed_order.length && proposal.previous_order.every((id, index) => String(id) === String(proposal.proposed_order[index])) && <p>Ordre inchangé ; le trajet est recalculé depuis la position actuelle.</p>}
      <RouteMap routes={[{ ...proposal, depot_coordinates: proposal.depot_coordinates ?? proposal.parent.depot_coordinates }]} orders={orders} />
      <p role="status">{secondsLeft > 0 ? `Expiration dans ${secondsLeft} s.` : "Proposition expirée : demande une nouvelle replanification."}</p>
      <button type="button" disabled={busy || secondsLeft === 0 || proposal.requires_approval !== true} onClick={approve}>Approuver et publier</button>{" "}
      <button type="button" disabled={busy} onClick={() => handlePropose(proposal.parent)}>Recalculer la proposition</button>
    </div>}
  </section>;
}
