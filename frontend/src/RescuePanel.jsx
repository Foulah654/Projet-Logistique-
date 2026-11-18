import { useEffect, useRef, useState } from "react";

async function rescueApi(path, { signal, body } = {}) {
  const response = await fetch(`/api/fleet/rescue${path}`, {
    credentials: "same-origin",
    signal,
    ...(body !== undefined ? {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" },
      body: JSON.stringify(body),
    } : {}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(typeof data?.detail === "string" ? data.detail : `Secours indisponible (${response.status}).`);
  }
  return data;
}

export default function RescuePanel({ orders = [], onChanged }) {
  const [missions, setMissions] = useState([]);
  const [incidentId, setIncidentId] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const actionPending = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    rescueApi("/missions", { signal: controller.signal })
      .then((data) => setMissions(data.items))
      .catch((err) => { if (!controller.signal.aborted) setError(err.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, []);

  const incidents = new Map();
  for (const order of orders) {
    if (order.status === "incident" && order.incident_id) {
      incidents.set(order.incident_id, `${order.city || "Incident"} · ${order.vehicle_code || order.id}`);
    }
  }
  for (const mission of missions) {
    const carrying = mission.status === "transferred" && orders.some((order) =>
      ["loaded", "in_transit", "incident"].includes(order.status)
      && order.vehicle_code === mission.vehicle_code && order.driver_id === mission.driver_id);
    if (mission.status === "proposed" || mission.status === "approved" || carrying) {
      if (!incidents.has(mission.incident_id)) incidents.set(mission.incident_id, mission.incident_id);
    }
  }
  const selectedId = incidentId || incidents.keys().next().value || "";
  const selectedMissions = missions.filter((mission) => mission.incident_id === selectedId);
  const active = selectedMissions.find((mission) => mission.status === "approved")
    || selectedMissions.find((mission) => mission.status === "transferred")
    || selectedMissions.find((mission) => mission.status === "proposed");

  async function act(action) {
    if (!selectedId || actionPending.current || loading) return;
    actionPending.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const data = action === "propose"
        ? await rescueApi("/proposals", { body: { incident_id: selectedId } })
        : await rescueApi(`/${encodeURIComponent(active.rescue_id)}/${action}`, { body: {} });
      if (data.status === "blocked") {
        setError({
          position_panne_manquante: "Position de panne absente ou inexploitable. Une position récente du chauffeur ou des coordonnées de panne sont nécessaires.",
          position_secours_manquante: "Le dépôt du véhicule de secours ne possède pas de coordonnées exploitables.",
          routage_secours_indisponible: "Le calcul du trajet de récupération est indisponible. Réessayez après rétablissement du service routier.",
        }[data.reason] || "Aucun couple chauffeur et véhicule disponible avec la capacité requise. Réessayez après libération des ressources.");
        return;
      }
      // Retain the confirmed action even if a subsequent refresh fails.
      setMissions((items) => {
        const previous = items.find((item) => item.rescue_id === data.rescue_id);
        const updated = { ...previous, ...data, incident_id: selectedId, order_ids: data.orders || previous?.order_ids || [] };
        return [updated, ...items.filter((item) => item.rescue_id !== data.rescue_id)];
      });
      setNotice(action === "propose" ? "Proposition créée. Vérifiez les ressources avant approbation."
        : action === "approve" ? "Secours approuvé : chauffeur et véhicule réservés."
        : "Transfert confirmé. Les ressources restent réservées jusqu’à la dernière livraison.");
      try {
        const fresh = await rescueApi("/missions");
        setMissions(fresh.items);
        await onChanged?.();
      } catch (refreshError) {
        setError(`Opération enregistrée. Actualisation incomplète : ${refreshError.message}`);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      actionPending.current = false;
      setBusy(false);
    }
  }

  async function refresh() {
    if (actionPending.current) return;
    setLoading(true);
    setError("");
    try {
      const data = await rescueApi("/missions");
      setMissions(data.items);
      await onChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section id="rescue" className="panel" aria-labelledby="rescue-title" aria-busy={busy || loading}>
      <div className="section-heading">
        <div><p className="eyebrow">CONTINUITÉ DES LIVRAISONS</p><h2 id="rescue-title">Secours après panne</h2></div>
        <button type="button" className="secondary" disabled={busy || loading} onClick={refresh}>Actualiser les secours</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="success" role="status">{notice}</p>}
      {loading && <p className="muted">Chargement des secours…</p>}
      {incidents.size === 0 ? <p className="empty-state">Aucun incident à traiter dans les commandes retournées.</p> : (
        <>
          <div className="field">
            <label htmlFor="rescue-incident">Incident à prendre en charge</label>
            <select id="rescue-incident" value={selectedId} disabled={busy || loading} onChange={(event) => { setIncidentId(event.target.value); setNotice(""); setError(""); }}>
              {[...incidents].map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
          </div>
          <p className="muted">Le secours récupère tous les colis encore chargés sur le véhicule en panne. Les commandes livrées sont exclues.</p>
          {active && (
            <div>
              <p><strong>{active.vehicle_code}</strong> · Chauffeur {active.driver_id}</p>
              <p>État : {{ proposed: "À approuver", approved: "Approuvé, récupération en cours", transferred: "Transfert confirmé" }[active.status] || active.status}</p>
              <p>{(active.order_ids || []).length} commande(s) · approche estimée : {active.recovery_distance_km ?? "—"} km / {active.recovery_minutes ?? "—"} min · récupération et transfert : {active.transfer_minutes ?? "—"} min</p>
              <p className="muted">{active.recovery_source === "osrm"
                ? "Trajet de récupération routier calculé avec OSRM."
                : "Trajet de récupération simulé ; les durées ne constituent pas une mesure routière réelle."}
                {" "}Départ estimé depuis le dépôt du véhicule de secours ; transfert physique estimé à 20 minutes.
              </p>
              <p className="muted">Position de panne : {{ gps: "dernier GPS récent", simulation: "position simulée", explicit: "coordonnées déclarées" }[active.breakdown_position_source] || "source non renseignée"}.</p>
              {active.recovery_warning && <p className="muted">{active.recovery_warning}</p>}
            </div>
          )}
          {!active && <button type="button" disabled={busy || loading} onClick={() => act("propose")}>Rechercher un secours</button>}
          {active?.status === "proposed" && <button type="button" disabled={busy || loading} onClick={() => act("approve")}>{busy ? "Approbation…" : "Approuver le secours"}</button>}
          {active?.status === "approved" && <>
            <p>Confirmez uniquement après le transfert physique de tous les colis vers le véhicule de secours.</p>
            <button type="button" disabled={busy || loading} onClick={() => act("transfer")}>{busy ? "Confirmation…" : "Confirmer le transfert physique"}</button>
          </>}
        </>
      )}
    </section>
  );
}
