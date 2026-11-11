import { useEffect, useState } from "react";
import "./App.css";
import ClientSpace from "./ClientSpace.jsx";
import OrdersPanel from "./OrdersPanel.jsx";
import DriverSpace from "./DriverSpace.jsx";

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    credentials: "same-origin",
    ...options,
  });

  const data = await response.json().catch(() => null);

  if (!response.ok) {
    const message =
      typeof data?.detail === "string"
        ? data.detail
        : `La requête a échoué (${response.status}).`;

    throw new Error(message);
  }

  return data;
}

export default function App() {
  const [user, setUser] = useState(null);
  const [summary, setSummary] = useState(null);
  const [depots, setDepots] = useState([]);
  const [stocks, setStocks] = useState([]);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [registerMode, setRegisterMode] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [initializing, setInitializing] = useState(true);

  async function loadDashboard() {
  const [summaryData, depotsData, stocksData] = await Promise.all([
    api("/dashboard/summary"),
    api("/dashboard/depots"),
    api("/dashboard/stocks"),
  ]);

  setSummary(summaryData);
  setDepots(depotsData.items);
  setStocks(stocksData.items);
}

  useEffect(() => {
    async function restoreSession() {
      try {
        const response = await fetch("/api/auth/me", {
          credentials: "same-origin",
        });

        if (response.status === 401) {
          return;
        }

        if (!response.ok) {
          throw new Error("Impossible de vérifier la session.");
        }

        const profile = await response.json();
        setUser(profile);

        if (profile.role === "responsable") {
          await loadDashboard();
        }
      } catch (err) {
        setError(err.message);
      } finally {
        setInitializing(false);
      }
    }

    restoreSession();
  }, []);

  async function login(event) {
    event.preventDefault();
    setError("");
    setNotice("");
    setBusy(true);

    try {
      await api("/auth/login", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-RouteWise-Request": "1",
        },
        body: JSON.stringify({ email, password }),
      });

      const profile = await api("/auth/me");
      setUser(profile);

      if (profile.role === "responsable") {
        await loadDashboard();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setPassword("");
      setBusy(false);
    }
  }

  async function register(event) {
    event.preventDefault();
    setError("");
    setNotice("");
    setBusy(true);

    try {
      await api("/auth/register", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-RouteWise-Request": "1",
        },
        body: JSON.stringify({ name, email, password }),
      });

      setRegisterMode(false);
      setName("");
      setPassword("");
      setNotice("Compte client créé. Tu peux maintenant te connecter.");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function refreshDashboard() {
    setError("");
    setBusy(true);

    try {
      await loadDashboard();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setError("");
    setBusy(true);

    try {
      await api("/auth/logout", {
        method: "POST",
        headers: { "X-RouteWise-Request": "1" },
      });

      setUser(null);
      setSummary(null);
      setDepots([]);
      setStocks([]);
      setPassword("");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (initializing) {
    return <main className="loading">Chargement de RouteWise…</main>;
  }

  return (
    <main className="page">
      <header className="header">
        <div>
          <p className="eyebrow">LOGISTIQUE AU MAROC</p>
          <h1>RouteWise</h1>
          <p>Allocation des stocks et suivi des livraisons</p>
        </div>

        {user && (
          <button onClick={logout} disabled={busy}>
            Se déconnecter
          </button>
        )}
      </header>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {notice && (
        <p className="success" role="status">
          {notice}
        </p>
      )}

      {!user ? (
        <section className="panel login">
         <h2>{registerMode ? "Créer un compte client" : "Connexion RouteWise"}</h2>
            <p>Connecte-toi avec ton compte.</p>

          <form onSubmit={registerMode ? register : login}>
            {registerMode && (
              <>
                <label htmlFor="name">Nom</label>
                <input
                  id="name"
                  type="text"
                  autoComplete="name"
                  minLength={2}
                  maxLength={100}
                  required
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </>
            )}
            <label htmlFor="email">Adresse email</label>
            <input
              id="email"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />

            <label htmlFor="password">Mot de passe</label>
            <input
              id="password"
              type="password"
              autoComplete={registerMode ? "new-password" : "current-password"}
              minLength={registerMode ? 15 : undefined}
              maxLength={128}
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />

            <button type="submit" disabled={busy}>
              {busy ? "Connexion…" : "Se connecter"}
            </button>
          </form>

          <button
            className="secondary-button"
            type="button"
            onClick={() => {
              setRegisterMode((current) => !current);
              setError("");
              setNotice("");
            }}
            disabled={busy}
          >
            {registerMode ? "J’ai déjà un compte" : "Créer un compte client"}
          </button>
        </section>
        ) : user.role === "client" ? (
  <ClientSpace user={user} />
        ) : user.role === "chauffeur" ? (
          <DriverSpace user={user} />
) : user.role !== "responsable" ? (
          <section className="panel">
         <h2>Accès responsable requis</h2>
        <p>Ce compte possède le rôle {user.role}.</p>
        </section>
        ) : (
        <>
          <section className="toolbar">
            <div>
              <h2>Tableau de bord</h2>
              <p>Connecté en tant que {user.email}</p>
            </div>
            <button onClick={refreshDashboard} disabled={busy}>
              {busy ? "Actualisation…" : "Actualiser"}
            </button>
          </section>

          {summary && (
            <section className="cards" aria-label="Indicateurs">
              <article className="card">
                <span>Dépôts actifs</span>
                <strong>{summary.depots}</strong>
              </article>
              <article className="card">
                <span>Véhicules disponibles</span>
                <strong>
                  {summary.vehicles.available}
                  <small> / {summary.vehicles.total}</small>
                </strong>
              </article>
              <article className="card">
                <span>Stock disponible</span>
                <strong>{summary.stock.available}</strong>
              </article>
              <article className="card">
                <span>Commandes</span>
                <strong>{summary.orders}</strong>
              </article>
            </section>
          )}

          <section className="panel">
            <h2>Réseau de dépôts</h2>
            <div className="table-wrapper">
              <table>
                <thead>
                  <tr>
                    <th>Code</th>
                    <th>Nom</th>
                    <th>Ville</th>
                    <th>État</th>
                  </tr>
                </thead>
                <tbody>
                  {depots.map((depot) => (
                    <tr key={depot.code}>
                      <td>{depot.code}</td>
                      <td>{depot.name}</td>
                      <td>{depot.city}</td>
                      <td>{depot.active ? "Actif" : "Inactif"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel stock-panel">
  <h2>Stocks par dépôt</h2>

  <div className="table-wrapper">
    <table>
      <thead>
        <tr>
          <th>Dépôt</th>
          <th>Produit</th>
          <th>Physique</th>
          <th>Réservé</th>
          <th>Disponible</th>
        </tr>
      </thead>

      <tbody>
        {stocks.map((stock) => (
          <tr key={`${stock.depot_code}-${stock.product_code}`}>
            <td>{stock.depot_code}</td>
            <td>{stock.product_code}</td>
            <td>{stock.physical_quantity}</td>
            <td>{stock.reserved_quantity}</td>
            <td>{stock.available_quantity}</td>
          </tr>
        ))}

        {stocks.length === 0 && (
          <tr>
            <td colSpan={5}>Aucun stock enregistré.</td>
          </tr>
        )}
      </tbody>
    </table>
  </div>
</section>
<OrdersPanel />
        </>
      )}
    </main>
  );
}
