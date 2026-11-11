import { useState } from "react";

function readableError(data, fallback) {
  if (typeof data?.detail === "string") return data.detail;
  if (Array.isArray(data?.detail)) return data.detail.map((item) => item.msg || "Champ invalide").join(". ");
  return fallback;
}

async function fleetApi(path, options = {}) {
  const response = await fetch(`/api${path}`, { credentials: "same-origin", ...options });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(readableError(data, "Opération impossible."));
  return data;
}

export default function DriverManagement({ vehicles, onChanged }) {
  const [form, setForm] = useState({ name: "", email: "", password: "", vehicleCode: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  function updateField(event) {
    const { name, value } = event.target;
    setForm((previous) => ({ ...previous, [name]: value }));
    setError("");
    setMessage("");
  }

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const driver = await fleetApi("/fleet/drivers", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" },
        body: JSON.stringify({ name: form.name, email: form.email, password: form.password }),
      });
      try {
        await fleetApi(`/fleet/vehicles/${encodeURIComponent(form.vehicleCode)}/driver`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-RouteWise-Request": "1" },
          body: JSON.stringify({ driver_id: driver.id }),
        });
        setMessage(`Compte chauffeur créé et associé à ${form.vehicleCode}.`);
        setForm({ name: "", email: "", password: "", vehicleCode: "" });
        await onChanged();
      } catch (assignmentError) {
        setError(`Compte créé, mais l’association au véhicule a échoué : ${assignmentError.message}`);
        await onChanged();
      }
    } catch (creationError) {
      setError(creationError.message);
    } finally {
      setBusy(false);
    }
  }

  const assignableVehicles = vehicles.filter((vehicle) => ["available", "assigned"].includes(vehicle.status));
  return <section className="panel driver-management"><div className="section-heading"><div><p className="eyebrow">ADMINISTRATION DE LA FLOTTE</p><h2>Ajouter un chauffeur</h2><p className="muted">Le compte est créé par le responsable avec le mot de passe choisi, puis associé à un véhicule disponible.</p></div></div>
    {error && <p className="error" role="alert">{error}</p>}{message && <p className="success" role="status">{message}</p>}
    <form onSubmit={submit}><div className="form-two"><div className="field"><label htmlFor="driver-name">Nom complet</label><input id="driver-name" name="name" type="text" minLength={2} maxLength={100} autoComplete="name" value={form.name} onChange={updateField} required /></div><div className="field"><label htmlFor="driver-email">Adresse e-mail</label><input id="driver-email" name="email" type="email" autoComplete="username" value={form.email} onChange={updateField} required /></div></div><div className="form-two"><div className="field"><label htmlFor="driver-password">Mot de passe temporaire choisi</label><input id="driver-password" name="password" type="password" minLength={15} maxLength={128} autoComplete="new-password" value={form.password} onChange={updateField} required /><span className="field-help">15 caractères minimum. Aucun mot de passe n’est généré automatiquement.</span></div><div className="field"><label htmlFor="driver-vehicle">Véhicule à associer</label><select id="driver-vehicle" name="vehicleCode" value={form.vehicleCode} onChange={updateField} required><option value="">Choisir un véhicule</option>{assignableVehicles.map((vehicle) => <option key={vehicle.code} value={vehicle.code}>{vehicle.code} · {vehicle.depot_code} · capacité {vehicle.capacity}</option>)}</select><span className="field-help">Seuls les véhicules disponibles ou déjà affectés sont proposés.</span></div></div><button type="submit" disabled={busy || assignableVehicles.length === 0}>{busy ? "Création en cours…" : "Créer et associer le chauffeur"}</button>{assignableVehicles.length === 0 && <p className="field-help">Aucun véhicule compatible n’est disponible pour une association.</p>}</form>
  </section>;
}
