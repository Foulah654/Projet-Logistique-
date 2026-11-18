import RouteMap from "./RouteMap";
import { MapContainer, Marker, Popup, TileLayer } from "react-leaflet";
import "leaflet/dist/leaflet.css";

const CASABLANCA = [33.580, -7.625];
const statusLabels = { pending_assignment: "En attente", stock_reserved: "Stock réservé", loaded: "Chargée", in_transit: "En livraison", delivered: "Livrée", cancelled: "Annulée" };

export default function MapPanel({ orders = [], depots = [], routes = [] }) {
  const mappedOrders = orders.filter((order) => Number.isFinite(order.latitude) && Number.isFinite(order.longitude));
  const mappedDepots = depots.filter((depot) => Array.isArray(depot.location?.coordinates) && depot.location.coordinates.length === 2);
  const center = mappedDepots.length ? [mappedDepots[0].location.coordinates[1], mappedDepots[0].location.coordinates[0]] : CASABLANCA;
  if (routes.length > 0) return <section className="panel map-panel"><RouteMap routes={routes} orders={orders} /></section>;
  return <section className="panel map-panel"><div className="section-heading"><div><p className="eyebrow">CARTOGRAPHIE</p><h3>{depots.length ? "Réseau de dépôts" : "Points de livraison"}</h3><p className="muted">{depots.length ? "Les coordonnées proviennent des dépôts configurés." : "Les points affichés sont ceux fournis par les clients."}</p></div><span className="count-badge">{mappedDepots.length + mappedOrders.length} point(s)</span></div><MapContainer center={center} zoom={depots.length ? 7 : 10} scrollWheelZoom={false}><TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />{mappedDepots.map((depot) => <Marker key={depot.code} position={[depot.location.coordinates[1], depot.location.coordinates[0]]}><Popup><strong>{depot.name}</strong><br />{depot.city}</Popup></Marker>)}{mappedOrders.map((order) => <Marker key={order.id} position={[order.latitude, order.longitude]}><Popup><span>{order.city} — {statusLabels[order.status] || order.status}</span></Popup></Marker>)}</MapContainer>{mappedDepots.length + mappedOrders.length === 0 && <p className="empty-state">Aucun point géolocalisé.</p>}</section>;
}
