import TrackingPanel from "./TrackingPanel.jsx";
import { useEffect, useRef, useState } from "react";
import MapPanel from "./MapPanel.jsx";

async function clientApi(path, options = {}) {
  const response = await fetch(`/api${path}`, { credentials: "same-origin", ...options });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Requête refusée (${response.status}).`);
  return data;
}

function displayDate(value) { return new Intl.DateTimeFormat("fr-MA", { dateStyle: "short", timeStyle: "short", timeZone: "Africa/Casablanca" }).format(new Date(value)); }
const statusLabels = { pending_assignment: "En attente", stock_reserved: "Stock réservé", loaded: "Chargée", in_transit: "En livraison", delivered: "Livrée", cancelled: "Annulée" };
const statusTone = { pending_assignment: "status-neutral", stock_reserved: "status-info", loaded: "status-info", in_transit: "status-warning", delivered: "status-success", cancelled: "status-neutral" };

export default function ClientSpace({ user }) {
  const [products, setProducts] = useState([]); const [orders, setOrders] = useState([]);
  const [form, setForm] = useState({ product_code: "", quantity: "1", address: "", city: "", zone: "", latitude: "", longitude: "", window_start: "", window_end: "" });
  const [loading, setLoading] = useState(true); const [busy, setBusy] = useState(false); const [cancellingId, setCancellingId] = useState(null); const [error, setError] = useState(""); const [message, setMessage] = useState("");
  const requestId = useRef(null); const submitting = useRef(false);
  const refreshVersion = useRef(0);
  const [refreshError, setRefreshError] = useState("");
  async function loadOrders(signal) {
    const version = ++refreshVersion.current;
    const data = await clientApi("/orders/mine", { signal, cache: "no-store" });
    if (!signal?.aborted && version === refreshVersion.current) setOrders(data.items);
  }
  useEffect(() => {
    let stopped = false; let timer; let controller; let catalogLoaded = false;
    async function poll(initial = false) {
      if (initial || !document.hidden) {
        controller = new AbortController();
        const timeout = window.setTimeout(() => controller.abort(), 10000);
        try {
          if (!catalogLoaded) {
            const [catalog] = await Promise.all([clientApi("/catalog/products", { signal: controller.signal }), loadOrders(controller.signal)]);
            if (!stopped) { setProducts(catalog.items); catalogLoaded = true; }
          } else await loadOrders(controller.signal);
          if (!stopped) setRefreshError("");
        } catch (err) {
          if (!stopped) setRefreshError(err.name === "AbortError" ? "Actualisation des commandes : délai dépassé." : err.message);
        } finally {
          window.clearTimeout(timeout); controller.abort();
          if (!stopped && initial) setLoading(false);
        }
      }
      if (!stopped) timer = window.setTimeout(() => poll(), 25000);
    }
    void poll(true);
    return () => { stopped = true; window.clearTimeout(timer); controller?.abort(); };
  }, []);
  function updateField(event) { const { name, value } = event.target; setForm((previous) => ({ ...previous, [name]: value })); requestId.current = null; setMessage(""); }
  async function submitOrder(event) {
    event.preventDefault(); if (submitting.current) return; submitting.current = true; setBusy(true); setError(""); setMessage("");
    try {
      const start = new Date(form.window_start); const end = new Date(form.window_end);
      if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || start <= new Date() || end <= start) throw new Error("Choisis un créneau futur avec une fin après le début.");
      if ((form.latitude === "") !== (form.longitude === "")) throw new Error("Renseigne les deux coordonnées ou aucune.");
      requestId.current ??= crypto.randomUUID();
      const location = form.latitude === "" ? {} : { latitude: Number(form.latitude), longitude: Number(form.longitude) };
      await clientApi("/orders", { method: "POST", headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" }, body: JSON.stringify({ ...form, zone: form.zone || null, latitude: undefined, longitude: undefined, ...location, quantity: Number(form.quantity), request_id: requestId.current, window_start: start.toISOString(), window_end: end.toISOString() }) });
      setMessage("Commande enregistrée, en attente d’affectation."); setForm((previous) => ({ ...previous, product_code: "", quantity: "1" })); requestId.current = null;
      try { await loadOrders(); } catch { setError("La commande est enregistrée, mais l’historique n’a pas pu être actualisé."); }
    } catch (err) { setError(err.message); } finally { submitting.current = false; setBusy(false); }
  }
  async function cancelOrder(orderId) { if (cancellingId) return; setCancellingId(orderId); setError(""); setMessage(""); try { await clientApi(`/orders/${encodeURIComponent(orderId)}/cancel`, { method: "POST", headers: { "X-RouteWise-Request": "1" } }); setMessage("Commande annulée et réservation libérée."); await loadOrders(); } catch (err) { setError(err.message); } finally { setCancellingId(null); } }
  if (loading) return <section className="panel"><p className="muted">Chargement de votre espace…</p></section>;
  return <section className="client-space"><div className="section-heading"><div><p className="eyebrow">ESPACE CLIENT</p><h2>Vos livraisons</h2><p className="muted">Connecté en tant que {user.email}. Créez une commande et suivez son avancement.</p></div><span className="pill pill-blue">{orders.length} commande(s)</span></div>
    {error && <p className="error" role="alert">{error}</p>}{message && <p className="success" role="status">{message}</p>}
    {refreshError && <p className="error" role="alert">{refreshError}</p>}
    <TrackingPanel role="client" orders={orders} />
    <div className="client-grid"><section className="panel order-form-panel"><div className="section-heading"><div><p className="eyebrow">NOUVELLE DEMANDE</p><h3>Créer une commande</h3></div></div><p className="muted form-hint">Le créneau est interprété selon l’heure de votre appareil puis affiché dans l’heure du Maroc.</p><form onSubmit={submitOrder}><fieldset disabled={busy} className="order-fields"><div className="form-two"><div className="field"><label htmlFor="product">Produit</label><select id="product" name="product_code" value={form.product_code} onChange={updateField} required><option value="">Choisir un produit</option>{products.map((product) => <option key={product.code} value={product.code}>{product.name} — {product.code}</option>)}</select></div><div className="field"><label htmlFor="quantity">Quantité</label><input id="quantity" name="quantity" type="number" min="1" max="1000" step="1" value={form.quantity} onChange={updateField} required /></div></div><div className="field"><label htmlFor="address">Adresse de livraison</label><input id="address" name="address" minLength={5} maxLength={300} placeholder="Ex. 12, rue des Orangers" value={form.address} onChange={updateField} required /></div><div className="form-two"><div className="field"><label htmlFor="city">Ville</label><input id="city" name="city" minLength={2} maxLength={100} placeholder="Casablanca" value={form.city} onChange={updateField} required /></div><div className="field"><label htmlFor="zone">Zone <span className="optional">facultatif</span></label><input id="zone" name="zone" maxLength={100} placeholder="Centre-ville" value={form.zone} onChange={updateField} /></div></div><div className="form-two"><div className="field"><label htmlFor="latitude">Latitude <span className="optional">facultatif</span></label><input id="latitude" name="latitude" type="number" min="-90" max="90" step="any" placeholder="33.5731" value={form.latitude} onChange={updateField} /></div><div className="field"><label htmlFor="longitude">Longitude <span className="optional">facultatif</span></label><input id="longitude" name="longitude" type="number" min="-180" max="180" step="any" placeholder="-7.5898" value={form.longitude} onChange={updateField} /></div></div><div className="form-two"><div className="field"><label htmlFor="start">Début du créneau</label><input id="start" name="window_start" type="datetime-local" value={form.window_start} onChange={updateField} required /></div><div className="field"><label htmlFor="end">Fin du créneau</label><input id="end" name="window_end" type="datetime-local" value={form.window_end} onChange={updateField} required /></div></div><button type="submit">{busy ? "Enregistrement…" : "Envoyer la commande"}</button></fieldset></form></section><MapPanel orders={orders} /></div>
    <section className="panel order-history"><div className="section-heading"><div><p className="eyebrow">SUIVI</p><h3>Historique des commandes</h3></div></div><div className="table-wrapper"><table><thead><tr><th>Produit</th><th>Destination</th><th>Créneau</th><th>Statut</th><th>Action</th></tr></thead><tbody>{orders.map((order) => <tr key={order.id}><td><strong>{order.product_code}</strong><small className="table-subtitle">Quantité : {order.quantity}</small></td><td>{order.city}<small className="table-subtitle">{order.address}</small></td><td>{displayDate(order.window_start)}<small className="table-subtitle">→ {displayDate(order.window_end)}</small></td><td><span className={`status-badge ${statusTone[order.status] || "status-neutral"}`}>{statusLabels[order.status] || order.status}</span></td><td>{(order.status === "pending_assignment" || order.status === "stock_reserved") && <button type="button" className="secondary-button" onClick={() => cancelOrder(order.id)} disabled={cancellingId !== null}>{cancellingId === order.id ? "Annulation…" : "Annuler"}</button>}</td></tr>)}{orders.length === 0 && <tr><td colSpan={5}>Aucune commande enregistrée.</td></tr>}</tbody></table></div></section>
  </section>;
}
