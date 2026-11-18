import { useEffect } from "react";
import { divIcon } from "leaflet";
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from "react-leaflet";
import "leaflet/dist/leaflet.css";

const colors = ["#2563eb", "#b45309", "#15803d", "#9333ea"];

function position(coordinates) {
  return Array.isArray(coordinates) && coordinates.length >= 2 &&
    Number.isFinite(coordinates[0]) && Number.isFinite(coordinates[1]) &&
    Math.abs(coordinates[0]) <= 180 && Math.abs(coordinates[1]) <= 90
    ? [coordinates[1], coordinates[0]] : null;
}

function FitRoutes({ points }) {
  const map = useMap();
  useEffect(() => {
    if (points.length) map.fitBounds(points, { padding: [30, 30], maxZoom: 14 });
  }, [map, points]);
  return null;
}

function markerIcon(label, color) {
  return divIcon({
    className: "route-stop-marker",
    html: `<span style="display:grid;place-items:center;width:28px;height:28px;border:2px solid white;border-radius:50%;background:${color};color:white;font-weight:bold;box-shadow:0 1px 4px #555">${label}</span>`,
    iconSize: [28, 28], iconAnchor: [14, 14],
  });
}

export default function RouteMap({ routes = [], orders = [] }) {
  const mapped = routes.map((route, index) => {
    const depot = position(route.depot_coordinates?.coordinates ?? route.depot_coordinates);
    const stops = (route.stops ?? []).map((stop, stopIndex) => {
      const order = orders.find((item) => String(item.id) === String(stop.order_id ?? stop.id));
      const point = position(stop.coordinates?.coordinates ?? stop.coordinates) ??
        position([stop.longitude ?? order?.longitude, stop.latitude ?? order?.latitude]);
      return { stop, order, point, number: stopIndex + 1 };
    });
    const geometry = route.geometry?.type === "LineString" &&
      Array.isArray(route.geometry.coordinates) ? route.geometry.coordinates.map(position) : [];
    const hasGeometry = geometry.length >= 2 && geometry.every(Boolean);
    const origin = route.position_source ? position(route.stops?.[0]?.segment_origin) : depot;
    const fallback = [origin, ...stops.map((stop) => stop.point), depot].filter(Boolean);
    return { route, depot, stops, line: hasGeometry ? geometry : fallback,
      simulated: !hasGeometry || /simul|geodes|fallback|straight/i.test(`${route.routing_source ?? ""} ${route.matrix_provenance ?? ""}`),
      color: colors[index % colors.length] };
  });
  const points = mapped.flatMap((item) => [...item.line, ...item.stops.map((stop) => stop.point), item.depot].filter(Boolean));
  if (!routes.length) return null;
  return <div className="map-panel">
    <h3>Itinéraires et arrêts</h3>
    {mapped.map((item, index) => <div key={item.route.id ?? index} role="status">
      <strong style={{ color: item.color }}>Tournée {index + 1}</strong>
      <p>{item.simulated ? "Simulation — tracé ou distances estimés." : "Tracé routier fourni par le moteur de routage."}
        {" "}{item.route.position_source ? "Départ depuis la position de replanification, retour au dépôt" : "Départ et retour au dépôt"} · arrêts numérotés dans l’ordre du plan.</p>
      {!item.depot && <p>Dépôt non géolocalisé : retour non vérifiable sur la carte.</p>}
      {item.stops.some((stop) => !stop.point) && <p>Certains arrêts ne disposent pas de coordonnées.</p>}
      {item.route.routing_source && <p>Source du tracé : {item.route.routing_source}</p>}
      {item.route.matrix_provenance && <p>Distances et durées : {typeof item.route.matrix_provenance === "string" ? item.route.matrix_provenance : JSON.stringify(item.route.matrix_provenance)}</p>}
      {item.route.routing_warning && <p className="error">{item.route.routing_warning}</p>}
    </div>)}
    {points.length > 0 ? <MapContainer center={points[0]} zoom={10} scrollWheelZoom={false} style={{ height: 380, width: "100%" }}>
      <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      <FitRoutes points={points} />
      {mapped.map((item, index) => <div key={item.route.id ?? index}>
        {item.line.length >= 2 && <Polyline positions={item.line} pathOptions={{ color: item.color, dashArray: item.simulated ? "8 6" : undefined }} />}
        {item.depot && <Marker position={item.depot} icon={markerIcon("D", item.color)}><Popup>Dépôt — {item.route.position_source ? "retour" : "départ et retour"} · tournée {index + 1}</Popup></Marker>}
        {item.stops.filter((stop) => stop.point).map(({ stop, order, point, number }) => <Marker key={`${stop.order_id ?? stop.id ?? number}-${number}`} position={point} icon={markerIcon(number, item.color)}>
          <Popup><strong>Arrêt {number} · tournée {index + 1}</strong><br />{order?.city ?? stop.city ?? "Livraison"}<br />{order?.address ?? stop.address ?? stop.order_id}</Popup>
        </Marker>)}
      </div>)}
    </MapContainer> : <p>Aucune coordonnée disponible pour ce plan.</p>}
  </div>;
}
