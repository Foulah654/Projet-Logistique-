import { useEffect, useState } from "react";
import RouteMap from "./RouteMap";

async function post(path, body) {
  const response = await fetch(`/api${path}`, {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-RouteWise-Request": "1",
    },
    ...(body !== undefined && { body: JSON.stringify(body) }),
  });

  const data = await response.json().catch(() => null);

  if (!response.ok) {
    throw new Error(
      typeof data?.detail === "string"
        ? data.detail
        : `Requête refusée (${response.status}).`
    );
  }

  return data;
}

function formatCompletion(stop) {
  const start = Date.parse(stop.planning_start);
  const minutes = stop.service_completion_minutes_from_plan_start;

  if (!Number.isFinite(start) || !Number.isFinite(minutes)) {
    return "Horaire indisponible";
  }

  return new Intl.DateTimeFormat("fr-MA", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: "Africa/Casablanca",
  }).format(new Date(start + minutes * 60_000));
}

export default function RoutingPanel({ orders, vehicles, onChanged }) {
  const [vehicleCode, setVehicleCode] = useState("");
  const [durationPolicy, setDurationPolicy] = useState("road");
  const [selectedIds, setSelectedIds] = useState([]);
  const [plan, setPlan] = useState(null);
  const [busy, setBusy] = useState(false);
  const [published, setPublished] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const vehicle = vehicles.find((item) => item.code === vehicleCode);
  const [eligibility, setEligibility] = useState(null);
  const [eligibilityError, setEligibilityError] = useState("");

  useEffect(() => {
    if (!vehicleCode) return;
    const controller = new AbortController();
    async function loadEligibility() {
      try {
        const response = await fetch(
          `/api/routes/eligibility?vehicle_code=${encodeURIComponent(vehicleCode)}`,
          { credentials: "same-origin", signal: controller.signal }
        );
        const data = await response.json();
        if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Éligibilité indisponible.");
        if (!Array.isArray(data.items)) throw new Error("Réponse d’éligibilité invalide.");
        if (!controller.signal.aborted) {
          setEligibility({ vehicleCode, orders, items: data.items });
          setEligibilityError("");
        }
      } catch (err) {
        if (!controller.signal.aborted) setEligibilityError(err.message);
      }
    }
    loadEligibility();
    return () => controller.abort();
  }, [vehicleCode, orders]);

  const eligibilityReady = eligibility?.vehicleCode === vehicleCode && eligibility?.orders === orders;
  const eligibilityById = new Map(
    (eligibilityReady ? eligibility.items : []).map((item) => [String(item.id), item])
  );
  const eligibleOrders = orders.filter((order) => eligibilityById.get(String(order.id))?.eligible === true);

  function clearPlan() {
    setPlan(null);
    setPublished(false);
    setError("");
    setNotice("");
  }

  function toggleOrder(id) {
    clearPlan();
    setSelectedIds((current) =>
      current.includes(id)
        ? current.filter((value) => value !== id)
        : [...current, id]
    );
  }

async function handleCalculate(event) {
      event.preventDefault();
  clearPlan();



  const ids = eligibleOrders
    .filter(
      (order) =>
        selectedIds.includes(order.id)
    )
    .map((order) => order.id);

  if (!vehicle || ids.length === 0) {
    setError(
      "Choisis un véhicule et au moins une commande avec un créneau non expiré."
    );
    return;
  }

  setBusy(true);

  try {
    const data = await post("/routes/plan", {
      vehicle_code: vehicle.code,
      order_ids: ids,
      duration_policy: durationPolicy,
    });

    setPlan(data);

    if (!data.plan_id) {
      setError("Aucune tournée réalisable pour cette sélection.");
    }
  } catch (err) {
    setError(err.message);
  } finally {
    setBusy(false);
  }
}

  async function publish() {
    if (!plan?.plan_id || published) return;

    setBusy(true);
    setError("");
    setNotice("");

    try {
      await post(
        `/routes/${encodeURIComponent(plan.plan_id)}/publish`
      );

      setPublished(true);
      setSelectedIds([]);
      setNotice("Tournée publiée.");

      try {
        await onChanged();
      } catch {
        setError(
          "Publication enregistrée, mais actualisation impossible. Actualise le tableau de bord."
        );
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" id="routing">
      <p className="eyebrow">PLANIFICATION</p>
      <h2>Préparer une tournée</h2>
      <p className="muted">
        Sélectionne les commandes déjà attribuées au chauffeur du véhicule.
        La provenance des distances et des tracés est indiquée avec le plan.
        Horaires affichés au Maroc.
      </p>

      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="success" role="status">{notice}</p>}

      <form onSubmit={handleCalculate}>
        <div className="field">
          <label htmlFor="routing-vehicle">Véhicule</label>
          <select
            id="routing-vehicle"
            required
            disabled={busy}
            value={vehicleCode}
            onChange={(event) => {
              setVehicleCode(event.target.value);
              setEligibility(null);
              setEligibilityError("");
              setSelectedIds([]);
              clearPlan();
            }}
          >
            <option value="">Choisir un véhicule</option>
            {vehicles
              .filter(
                (item) => item.driver_id && item.status === "assigned"
              )
              .map((item) => (
                <option key={item.code} value={item.code}>
                  {item.code} · {item.depot_code}
                </option>
              ))}
          </select>
        </div>

        <div className="field">
          <label htmlFor="routing-duration-policy">Politique de durée</label>
          <select id="routing-duration-policy" value={durationPolicy} disabled={busy}
            onChange={(event) => { setDurationPolicy(event.target.value); clearPlan(); }}>
            <option value="road">Routière (par défaut)</option>
            <option value="median">IA synthétique — médiane</option>
            <option value="p90">IA synthétique — P90 (prudente)</option>
          </select>
          <p className="muted">Les estimations IA reposent sur des données synthétiques ; elles ne représentent pas le trafic réel observé.</p>
        </div>

        <fieldset className="routing-options" disabled={busy}>
          <legend>Commandes à inclure</legend>
          {vehicleCode && !eligibilityReady && !eligibilityError && <p role="status">Vérification de l’éligibilité…</p>}
          {eligibilityError && <p className="error" role="alert">{eligibilityError}</p>}

          {orders.map((order) => (
            <label className="routing-option" key={order.id}>
              <input
                type="checkbox"
                disabled={eligibilityById.get(String(order.id))?.eligible !== true}
                checked={eligibilityById.get(String(order.id))?.eligible === true && selectedIds.includes(order.id)}
                onChange={() => toggleOrder(order.id)}
              />
              <span>
                {order.product_code} · {order.quantity} unité(s) ·{" "}
                {order.city}
                <small className="table-subtitle">{order.address}</small>
                {vehicleCode && eligibilityReady && eligibilityById.get(String(order.id))?.eligible !== true && (
                  <small className="table-subtitle">
                    {(eligibilityById.get(String(order.id))?.reasons ?? ["Éligibilité non fournie pour cette commande."])
                      .map((reason) => typeof reason === "string" ? reason : reason?.message ?? reason?.reason ?? reason?.code ?? JSON.stringify(reason))
                      .join(" · ") || "Commande inéligible (motif non fourni)."}
                  </small>
                )}
              </span>
            </label>
          ))}

          {eligibilityReady && eligibleOrders.length === 0 && (
            <p className="muted">
              Aucune commande éligible : vérifie l’affectation au chauffeur,
              le dépôt, les coordonnées et la date de fin du créneau.
            </p>
          )}
        </fieldset>

        <button
          type="submit"
          disabled={busy || !eligibilityReady || !eligibleOrders.some((order) => selectedIds.includes(order.id))}
        >
          {busy ? "Traitement…" : "Calculer la tournée"}
        </button>
      </form>

      {plan && (
        <div className="routing-result">
          <h3>Résultat du calcul</h3>
          <p>
            {plan.routes?.length ?? plan.route_ids?.length ?? 0} tournée(s) proposée(s).
          </p>

          {plan.routes?.length > 0 && <ul className="route-calculation-summary">
            {plan.routes.map((route, index) => (
              <li key={route.id ?? route._id ?? index}>
                <strong>{route.vehicle_code || `Tournée ${index + 1}`}</strong>
                {" · "}{Number.isFinite(route.distance_meters)
                  ? `${new Intl.NumberFormat("fr-MA", { maximumFractionDigits: 1 }).format(route.distance_meters / 1000)} km`
                  : "distance indisponible"}
                {" · "}{Number.isFinite(route.solver_duration_minutes)
                  ? `${route.solver_duration_minutes} min (${route.duration_policy || "routier"})`
                  : "durée indisponible"}
                {" · "}{route.routing_source || "source inconnue"}
              </li>
            ))}
          </ul>}

          <RouteMap routes={plan.routes ?? []} orders={orders} />

          <ol>
            {(plan.stops ?? plan.routes?.flatMap((route) => route.stops ?? []) ?? []).map((stop) => {
              const order = orders.find(
                (item) => item.id === stop.order_id
              );

              return (
                <li key={stop.order_id}>
                  <strong>{order?.city ?? "Livraison"}</strong>
                  {" · "}
                  {order?.address ?? stop.order_id}
                  <p className="muted">
                    Fin de service prévue : {formatCompletion(stop)}
                  </p>
                </li>
              );
            })}
          </ol>

          {(plan.unserved ?? []).length > 0 && (
            <div role="status">
              <h3>Éléments non retenus</h3>
              <ul>
                {plan.unserved.map((item, index) => (
                  <li key={index}>
                    {item.id ?? item.vehicle_code} : {item.reason}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <button
            type="button"
            onClick={publish}
            disabled={busy || !plan.plan_id || published}
          >
            {published ? "Tournée publiée" : "Publier cette tournée"}
          </button>
        </div>
      )}
    </section>
  );
}
