import { useEffect, useState } from "react";

export default function NotificationPanel() {
  const [items, setItems] = useState([]);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function poll(initial = false) {
      if (initial || !document.hidden) {
        try {
          const response = await fetch("/api/notifications", { credentials: "same-origin", cache: "no-store", signal: controller.signal });
          if (!response.ok) throw new Error("Notifications indisponibles");
          const data = await response.json();
          if (!controller.signal.aborted) { setItems(data.items); setError(""); }
        } catch (err) { if (!controller.signal.aborted) setError(err.message); }
      }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, 30000);
    }
    void poll(true);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, []);
  return <section className="panel"><h2>Notifications internes</h2>
    {error && <p role="status">{error}</p>}
    {items.length ? <ul>{items.map((item) => <li key={item.id}>{item.message} · {new Date(item.created_at).toLocaleString("fr-MA")}</li>)}</ul> : <p>Aucune notification.</p>}
  </section>;
}
