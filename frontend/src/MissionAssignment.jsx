import { useState } from "react";

export default function MissionAssignment({
  orders,
  vehicles,
  onChanged,
}) {
  const [orderId, setOrderId] = useState("");
  const [vehicleCode, setVehicleCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const candidates = orders.filter(
    (order) =>
      order.status === "stock_reserved" &&
      !order.driver_id &&
      !order.route_id
  );

  const selectedOrder = candidates.find(
    (order) => order.id === orderId
  );

  const compatibleVehicles = vehicles.filter(
    (vehicle) =>
      vehicle.driver_id &&
      vehicle.status === "assigned" &&
      selectedOrder &&
      vehicle.depot_code === selectedOrder.depot_code &&
      vehicle.capacity >= selectedOrder.quantity
  );

  async function assign(event) {
    event.preventDefault();
    setError("");
    setNotice("");

    const vehicle = compatibleVehicles.find(
      (item) => item.code === vehicleCode
    );

    if (!selectedOrder || !vehicle) {
      setError("Sélectionne une commande et un véhicule compatible.");
      return;
    }

    setBusy(true);

    try {
      const response = await fetch(
        `/api/fleet/orders/${encodeURIComponent(orderId)}/assign`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-RouteWise-Request": "1",
          },
          body: JSON.stringify({ driver_id: vehicle.driver_id }),
        }
      );

      const data = await response.json().catch(() => null);

      if (!response.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Affectation refusée (${response.status}).`
        );
      }

      setOrderId("");
      setVehicleCode("");
      setNotice("Commande attribuée au chauffeur.");

      try {
        await onChanged();
      } catch {
        setError(
          "Affectation enregistrée, mais actualisation impossible. Actualise le tableau de bord."
        );
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" id="mission-assignment">
      <p className="eyebrow">AFFECTATION</p>
      <h2>Attribuer une mission</h2>
      <p className="muted">
        Le stock doit être réservé et le véhicule associé à un chauffeur.
        Cette action attribue la mission ; elle ne calcule pas de tournée.
      </p>

      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="success" role="status">{notice}</p>}

      <form onSubmit={assign}>
        <div className="field">
          <label htmlFor="mission-order">Commande</label>
          <select
            id="mission-order"
            value={orderId}
            disabled={busy}
            required
            onChange={(event) => {
              setOrderId(event.target.value);
              setVehicleCode("");
              setError("");
              setNotice("");
            }}
          >
            <option value="">Choisir une commande</option>
            {candidates.map((order) => (
              <option key={order.id} value={order.id}>
                {order.product_code} · {order.quantity} unité(s) ·{" "}
                {order.city} · {order.depot_code} · {order.id.slice(-8)}
              </option>
            ))}
          </select>
        </div>

        <div className="field">
          <label htmlFor="mission-vehicle">Véhicule avec chauffeur</label>
          <select
            id="mission-vehicle"
            value={vehicleCode}
            disabled={busy || !selectedOrder}
            required
            onChange={(event) => setVehicleCode(event.target.value)}
          >
            <option value="">Choisir un véhicule</option>
            {compatibleVehicles.map((vehicle) => (
              <option key={vehicle.code} value={vehicle.code}>
                {vehicle.code} · {vehicle.depot_code} · capacité{" "}
                {vehicle.capacity}
              </option>
            ))}
          </select>
        </div>

        {selectedOrder && compatibleVehicles.length === 0 && (
          <p className="muted">
            Aucun véhicule avec chauffeur correspondant au dépôt et à la
            quantité demandée.
          </p>
        )}

        <button
          type="submit"
          disabled={busy || !orderId || !vehicleCode}
        >
          {busy ? "Affectation…" : "Attribuer au chauffeur"}
        </button>
      </form>
    </section>
  );
}