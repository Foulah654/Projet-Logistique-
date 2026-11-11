import { MapContainer, Marker, Popup, TileLayer } from "react-leaflet";
import "leaflet/dist/leaflet.css";

const CASABLANCA = [33.580, -7.625];

export default function MapPanel({ orders = [] }) {
  const mappedOrders = orders.filter(
    (order) => Number.isFinite(order.latitude) && Number.isFinite(order.longitude),
  );

  return (
    <section className="panel map-panel">
      <h3>Points de livraison</h3>
      <p>
        Carte de démonstration : les fonds proviennent d’OpenStreetMap et les
        points sont ceux fournis par le client.
      </p>
      <MapContainer center={CASABLANCA} zoom={10} scrollWheelZoom={false}>
        <TileLayer
          attribution="&copy; OpenStreetMap contributors"
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        {mappedOrders.map((order) => (
          <Marker key={order.id} position={[order.latitude, order.longitude]}>
            <Popup>
              <span>
                {order.city} — {order.status}
              </span>
            </Popup>
          </Marker>
        ))}
      </MapContainer>
      {mappedOrders.length === 0 && <p>Aucune commande géolocalisée.</p>}
    </section>
  );
}
