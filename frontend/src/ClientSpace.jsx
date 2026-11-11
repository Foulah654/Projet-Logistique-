import { useEffect, useRef, useState } from "react";
import MapPanel from "./MapPanel.jsx";

async function clientApi(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    credentials: "same-origin",
    ...options,
  });

  const data = await response.json().catch(() => null);

  if (!response.ok) {
    const message =
      typeof data?.detail === "string"
        ? data.detail
        : `Requête refusée (${response.status}). Vérifie les champs.`;

    throw new Error(message);
  }

  return data;
}

function displayDate(value) {
  return new Intl.DateTimeFormat("fr-MA", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: "Africa/Casablanca",
  }).format(new Date(value));
}

export default function ClientSpace({ user }) {
  const [products, setProducts] = useState([]);
  const [orders, setOrders] = useState([]);
  const [form, setForm] = useState({
    product_code: "",
    quantity: "1",
    address: "",
    city: "",
    zone: "",
    latitude: "",
    longitude: "",
    window_start: "",
    window_end: "",
  });
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [cancellingId, setCancellingId] = useState(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const requestId = useRef(null);
  const submitting = useRef(false);

  async function loadOrders() {
    const data = await clientApi("/orders/mine");
    setOrders(data.items);
  }

  useEffect(() => {
    const controller = new AbortController();

    async function load() {
      try {
        const [catalog, history] = await Promise.all([
          clientApi("/catalog/products", {
            signal: controller.signal,
          }),
          clientApi("/orders/mine", {
            signal: controller.signal,
          }),
        ]);

        setProducts(catalog.items);
        setOrders(history.items);
      } catch (err) {
        if (err.name !== "AbortError") {
          setError(err.message);
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    }

    load();
    return () => controller.abort();
  }, []);

  function updateField(event) {
    const { name, value } = event.target;

    setForm((previous) => ({ ...previous, [name]: value }));
    requestId.current = null;
    setMessage("");
  }

  async function submitOrder(event) {
    event.preventDefault();

    if (submitting.current) return;

    submitting.current = true;
    setBusy(true);
    setError("");
    setMessage("");

    try {
      const start = new Date(form.window_start);
      const end = new Date(form.window_end);

      if (
        !Number.isFinite(start.getTime()) ||
        !Number.isFinite(end.getTime()) ||
        start <= new Date() ||
        end <= start
      ) {
        throw new Error("Choisis un créneau futur avec une fin après le début.");
      }

      requestId.current ??= crypto.randomUUID();

      if ((form.latitude === "") !== (form.longitude === "")) {
        throw new Error("Renseigne les deux coordonnées ou aucune.");
      }

      const location =
        form.latitude === "" && form.longitude === ""
          ? {}
          : {
              latitude: Number(form.latitude),
              longitude: Number(form.longitude),
            };

      await clientApi("/orders", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-RouteWise-Request": "1",
        },
        body: JSON.stringify({
          ...form,
          zone: form.zone || null,
          latitude: undefined,
          longitude: undefined,
          ...location,
          quantity: Number(form.quantity),
          request_id: requestId.current,
          window_start: start.toISOString(),
          window_end: end.toISOString(),
        }),
      });

      setMessage("Commande enregistrée, en attente d’affectation.");
      setForm((previous) => ({
        ...previous,
        product_code: "",
        quantity: "1",
      }));
      requestId.current = null;

      try {
        await loadOrders();
      } catch {
        setError(
          "La commande est enregistrée, mais l’historique n’a pas pu être actualisé. Recharge la page."
        );
      }
    } catch (err) {
      setError(err.message);
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  async function cancelOrder(orderId) {
    if (cancellingId) return;

    setCancellingId(orderId);
    setError("");
    setMessage("");

    try {
      await clientApi(`/orders/${encodeURIComponent(orderId)}/cancel`, {
        method: "POST",
        headers: { "X-RouteWise-Request": "1" },
      });
      setMessage("Commande annulée et réservation libérée.");
      await loadOrders();
    } catch (err) {
      setError(err.message);
    } finally {
      setCancellingId(null);
    }
  }

  function statusLabel(status) {
    return {
      pending_assignment: "En attente d’affectation",
      stock_reserved: "Stock réservé",
      loaded: "Chargée",
      in_transit: "En livraison",
      delivered: "Livrée",
      cancelled: "Annulée",
    }[status] ?? status;
  }

  if (loading) {
    return <p>Chargement de l’espace client…</p>;
  }

  return (
    <section className="panel">
      <h2>Espace client</h2>
      <p>Connecté en tant que {user.email}</p>

      {error && <p className="error" role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}

      <h3>Nouvelle commande</h3>
      <p>
        Saisis le créneau selon l’heure de ton appareil.
        L’historique affiche l’heure du Maroc.
      </p>

      <form onSubmit={submitOrder}>
        <fieldset disabled={busy} className="order-fields">
          <label htmlFor="product">Produit</label>
          <select
            id="product"
            name="product_code"
            value={form.product_code}
            onChange={updateField}
            required
          >
            <option value="">Choisir un produit</option>
            {products.map((product) => (
              <option key={product.code} value={product.code}>
                {product.code} — {product.name}
              </option>
            ))}
          </select>

          <label htmlFor="quantity">Quantité</label>
          <input
            id="quantity"
            name="quantity"
            type="number"
            min="1"
            max="1000"
            step="1"
            value={form.quantity}
            onChange={updateField}
            required
          />

          <label htmlFor="address">Adresse de livraison</label>
          <input
            id="address"
            name="address"
            minLength={5}
            maxLength={300}
            value={form.address}
            onChange={updateField}
            required
          />

          <label htmlFor="city">Ville</label>
          <input
            id="city"
            name="city"
            minLength={2}
            maxLength={100}
            value={form.city}
            onChange={updateField}
            required
          />

          <label htmlFor="zone">Zone de livraison (facultatif)</label>
          <input
            id="zone"
            name="zone"
            maxLength={100}
            value={form.zone}
            onChange={updateField}
          />

          <label htmlFor="latitude">Latitude (facultatif)</label>
          <input
            id="latitude"
            name="latitude"
            type="number"
            min="-90"
            max="90"
            step="any"
            value={form.latitude}
            onChange={updateField}
          />

          <label htmlFor="longitude">Longitude (facultatif)</label>
          <input
            id="longitude"
            name="longitude"
            type="number"
            min="-180"
            max="180"
            step="any"
            value={form.longitude}
            onChange={updateField}
          />

          <label htmlFor="start">Début du créneau</label>
          <input
            id="start"
            name="window_start"
            type="datetime-local"
            value={form.window_start}
            onChange={updateField}
            required
          />

          <label htmlFor="end">Fin du créneau</label>
          <input
            id="end"
            name="window_end"
            type="datetime-local"
            value={form.window_end}
            onChange={updateField}
            required
          />

          <button type="submit">
            {busy ? "Enregistrement…" : "Envoyer la commande"}
          </button>
        </fieldset>
      </form>

      <h3>Mes dernières commandes</h3>
      <MapPanel orders={orders} />
      <div className="table-wrapper">
        <table>
          <thead>
            <tr>
              <th>Produit</th>
              <th>Quantité</th>
              <th>Ville</th>
              <th>Créneau au Maroc</th>
              <th>Statut</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {orders.map((order) => (
              <tr key={order.id} aria-label={statusLabel(order.status)}>
                <td>{order.product_code}</td>
                <td>{order.quantity}</td>
                <td>{order.city}</td>
                <td>
                  {displayDate(order.window_start)}
                  {" → "}
                  {displayDate(order.window_end)}
                </td>
                <td>
                  {order.status === "pending_assignment"
                    ? "En attente d’affectation"
                    : order.status}
                </td>
                <td>
                  {(order.status === "pending_assignment" ||
                    order.status === "stock_reserved") && (
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => cancelOrder(order.id)}
                      disabled={cancellingId !== null}
                    >
                      {cancellingId === order.id ? "Annulation…" : "Annuler"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
            {orders.length === 0 && (
              <tr>
                <td colSpan={5}>Aucune commande enregistrée.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
