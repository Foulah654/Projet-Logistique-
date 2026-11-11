import { MapContainer, Marker, Popup, TileLayer } from "react-leaflet";
import "leaflet/dist/leaflet.css";

const CASABLANCA = [33.580, -7.625];
const statusLabels = { pending_assignment: "En attente", stock_reserved: "Stock réservé", loaded: "Chargée", in_transit: "En livraison", delivered: "Livrée", cancelled: "Annulée" };

export default function MapPanel({ orders = [] }) {
  const mappedOrders = orders.filter((order) => Number.isFinite(order.latitude) && Number.isFinite(order.longitude));
  return <section className="panel map-panel"><div className="section-heading"><div><p className="eyebrow">CARTOGRAPHIE</p><h3>Points de livraison</h3><p className="muted">Les points affichés sont ceux fournis par les clients.</p></div><span className="count-badge">{mappedOrders.length} point(s)</span></div><MapContainer center={CASABLANCA} zoom={10} scrollWheelZoom={false}><TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />{mappedOrders.map((order) => <Marker key={order.id} position={[order.latitude, order.longitude]}><Popup><span>{order.city} — {statusLabels[order.status] || order.status}</span></Popup></Marker>)}</MapContainer>{mappedOrders.length === 0 && <p className="empty-state">Aucune commande géolocalisée.</p>}</section>;
}
