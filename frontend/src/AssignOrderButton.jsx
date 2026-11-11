import { useRef, useState } from "react";

export default function AssignOrderButton({ order, onAssigned }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submitting = useRef(false);

  async function assignOrder() {
    if (submitting.current) return;

    submitting.current = true;
    setBusy(true);
    setError("");

    try {
      const response = await fetch(
        `/api/orders/${encodeURIComponent(order.id)}/assign`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "X-RouteWise-Request": "1",
          },
        }
      );

      const data = await response.json().catch(() => null);

      if (!response.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Affectation impossible (${response.status}).`
        );
      }

      await onAssigned();
    } catch (err) {
      setError(err.message);
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  if (order.status === "stock_reserved") {
    return <span>Stock réservé — {order.depot_code}</span>;
  }

  if (order.status !== "pending_assignment") {
    return <span>—</span>;
  }

  return (
    <div>
      <button onClick={assignOrder} disabled={busy}>
        {busy ? "Affectation…" : "Affecter au dépôt"}
      </button>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}