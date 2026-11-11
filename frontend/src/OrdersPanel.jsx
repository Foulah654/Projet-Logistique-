import { useEffect, useState } from "react";
import AssignOrderButton from "./AssignOrderButton.jsx";

function formatDate(value) {
  return new Intl.DateTimeFormat("fr-MA", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: "Africa/Casablanca",
  }).format(new Date(value));
}

export default function OrdersPanel() {
  const [orders, setOrders] = useState([]);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");

  async function loadOrders(signal) {
    setBusy(true);
    setError("");

    try {
      const response = await fetch("/api/dashboard/orders", {
        credentials: "same-origin",
        signal,
      });

      if (!response.ok) {
        throw new Error(
          response.status === 401
            ? "Session expirée. Reconnecte-toi."
            : "Impossible de charger les commandes."
        );
      }

      const data = await response.json();
      setOrders(data.items);
    } catch (err) {
      if (err.name !== "AbortError") {
        setError(err.message);
      }
    } finally {
      if (!signal?.aborted) {
        setBusy(false);
      }
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    const initialLoad = window.setTimeout(() => {
      if (!controller.signal.aborted) {
        void loadOrders(controller.signal);
      }
    }, 0);

    return () => {
      window.clearTimeout(initialLoad);
      controller.abort();
    };
  }, []);

  return (
    <section className="panel stock-panel">
      <div className="toolbar">
        <h2>Dernières commandes</h2>

        <button onClick={() => loadOrders()} disabled={busy}>
          {busy ? "Chargement…" : "Actualiser les commandes"}
        </button>
      </div>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      <p>Les 50 commandes les plus récentes sont affichées.</p>

      <div className="table-wrapper">
        <table>
          <thead>
            <tr>
              <th>Produit</th>
              <th>Quantité</th>
              <th>Destination</th>
              <th>Créneau au Maroc</th>
              <th>Statut</th>
              <th>Affectation</th>
            </tr>
          </thead>

          <tbody>
            {orders.map((order) => (
              <tr key={order.id}>
                <td>{order.product_code}</td>
                <td>{order.quantity}</td>

                <td>
                  {order.city}
                  <br />
                  <small>{order.address}</small>
                </td>

                <td>
                  {formatDate(order.window_start)}
                  {" → "}
                  {formatDate(order.window_end)}
                </td>

                <td>
                  {order.status === "pending_assignment"
                    ? "En attente d’affectation"
                    : order.status === "stock_reserved"
                      ? "Stock réservé"
                      : order.status}
                </td>

                <td>
                  <AssignOrderButton
                    order={order}
                    onAssigned={() => loadOrders()}
                  />
                </td>
              </tr>
            ))}

            {!busy && !error && orders.length === 0 && (
              <tr>
                <td colSpan={6}>Aucune commande enregistrée.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
