import { useEffect, useState } from "react";

async function driverApi(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    credentials: "same-origin",
    ...options,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(
      typeof data?.detail === "string" ? data.detail : `Erreur ${response.status}`,
    );
  }
  return data;
}

function statusLabel(status) {
  return {
    stock_reserved: "Stock réservé",
    loaded: "Chargée",
    in_transit: "En livraison",
    delivered: "Livrée",
    incident: "Incident",
  }[status] ?? status;
}

export default function DriverSpace({ user }) {
  const [missions, setMissions] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function loadMissions() {
    const data = await driverApi("/fleet/driver/missions");
    setMissions(data.items);
  }

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadMissions().catch((err) => setError(err.message));
    }, 0);
    return () => window.clearTimeout(timer);
  }, []);

  async function transition(orderId, action) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await driverApi(`/orders/${encodeURIComponent(orderId)}/${action}`, {
        method: "POST",
        headers: { "X-RouteWise-Request": "1" },
      });
      setMessage("Mission actualisée.");
      await loadMissions();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function reportIncident(orderId) {
    setBusy(true);
    setError("");
    try {
      await driverApi(`/fleet/driver/missions/${encodeURIComponent(orderId)}/incident`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" },
        body: JSON.stringify({ kind: "breakdown", description: "Panne signalée par le chauffeur" }),
      });
      setMessage("Incident signalé au responsable.");
      await loadMissions();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel driver-space">
      <h2>Espace chauffeur</h2>
      <p>Connecté en tant que {user.email}. Les missions affichées sont les tiennes.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {message && <p className="success" role="status">{message}</p>}
      <div className="table-wrapper">
        <table>
          <thead>
            <tr>
              <th>Ordre</th>
              <th>Destination</th>
              <th>Créneau</th>
              <th>Statut</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {missions.map((mission) => (
              <tr key={mission.id}>
                <td>{mission.product_code} × {mission.quantity}</td>
                <td>{mission.city}<br /><small>{mission.address}</small></td>
                <td>{new Date(mission.window_start).toLocaleString("fr-MA")}</td>
                <td>{statusLabel(mission.status)}</td>
                <td className="driver-actions">
                  {mission.status === "stock_reserved" && <button type="button" disabled={busy} onClick={() => transition(mission.id, "load")}>Charger</button>}
                  {mission.status === "loaded" && <button type="button" disabled={busy} onClick={() => transition(mission.id, "depart")}>Démarrer</button>}
                  {mission.status === "in_transit" && <button type="button" disabled={busy} onClick={() => transition(mission.id, "deliver")}>Livrer</button>}
                  {(mission.status === "loaded" || mission.status === "in_transit") && <button type="button" className="secondary-button" disabled={busy} onClick={() => reportIncident(mission.id)}>Panne</button>}
                </td>
              </tr>
            ))}
            {missions.length === 0 && <tr><td colSpan={5}>Aucune mission attribuée.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}
