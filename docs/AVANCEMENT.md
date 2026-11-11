# RouteWise — avancement de la démonstration

Mise à jour : 11 novembre 2026. Ce document décrit uniquement les vérifications
effectivement exécutées dans l’environnement local du projet.

## Jalon 0 — audit et stabilisation initiale

### Confirmé

- Dépôt Git sur `main`, avec un historique limité à un checkpoint baseline de
  l’agent ; les fichiers applicatifs restent des changements locaux à protéger.
- Backend FastAPI compilable avec Python 3.11.9 dans `.venv`.
- MongoDB démarré par Docker Compose sur `127.0.0.1:27018`, avec replica set
  `rs0` et volume nommé existant conservé.
- `backend.seed` exécuté sans réinitialisation : 2 dépôts, 2 produits, 4
  documents de stock et 3 véhicules présents.
- `backend.check_transaction` exécuté : insertion dans transaction puis
  annulation vérifiée, sans document temporaire résiduel.
- Backend démarré avec Uvicorn : `/health`, `/health/db` et `/openapi.json`
  répondent correctement.
- Connexion MongoDB vérifiée avec `tz_aware=True`, `replicaSet="rs0"` et
  `directConnection=True` dans `backend/database.py`.
- La projection explicite et la conversion de `_id` de `GET /orders/mine`
  sont présentes dans `backend/orders.py`.
- Argon2id, sessions HttpOnly en cookie, contrôle de rôle, idempotence de
  création de commande et réservation transactionnelle sont présents dans le
  code existant.
- Le lint frontend a été corrigé dans `frontend/src/OrdersPanel.jsx` pour le
  chargement initial signalé par `react-hooks/set-state-in-effect`.
- Tests ciblés ajoutés dans `tests/test_contracts.py` pour CSRF applicatif,
  origine, Argon2id, empreinte de session et contrat de créneau.
- `npm audit --omit=dev --audit-level=high` : 0 vulnérabilité remontée.

## Tests et commandes exécutés

| Commande | Résultat |
|---|---|
| `python -m compileall -q backend tests` | OK |
| `python -m pytest -q` avant ajout des tests | 0 test découvert |
| `python -m backend.seed` | OK, données existantes préservées |
| `python -m backend.check_transaction` | OK, rollback vérifié |
| `docker compose up -d` | OK, aucun volume supprimé |
| `GET /health`, `GET /health/db`, `GET /openapi.json` | OK |
| `npm run lint` avant correction | 1 erreur dans `OrdersPanel.jsx` |
| `python -m pytest -q` après correction | 5 passed |
| `npm run lint` après correction | OK |
| `npm run build` | OK |
| `GET http://127.0.0.1:5173/` avec Vite | HTTP 200 |
| `npm audit --omit=dev --audit-level=high` | 0 vulnérabilité |

Les validations frontend et les tests ajoutés doivent être rejoués après ce
jalon. Aucun résultat de modèle IA, de tournée ou de performance n’est encore
présent ; aucune couverture nationale ne doit être revendiquée.

## Reste à implémenter par ordre de priorité

1. Rejouer le parcours client complet avec inscription dans l’interface,
   création idempotente et vérification d’isolement entre clients.
2. Ajouter les transitions serveur : annulation avant chargement, chargement
   idempotent, livraison, incidents et libération/transfert transactionnels.
3. Ajouter gestion des chauffeurs/véhicules, zones, coordonnées, matrices de
   démonstration et tournées avec validation d’un plan non périmé.
4. Ajouter l’espace chauffeur et le scénario panne → secours → transfert.
5. Ajouter le service de durée médiane / percentile 90 avec repli documenté,
   puis l’évaluation chronologique sur données clairement simulées si aucune
   donnée réelle sous licence n’est disponible.
6. Compléter les limites distribuées, les en-têtes de sécurité, la
   configuration HTTPS et les audits de dépendances (`pip-audit`, `npm audit`).
7. Produire un README d’installation/arrêt et un scénario de démonstration
   reproductible avec résultats réels et contrôles non exécutés explicitement.

## Blocages et limites actuels

- L’historique Git disponible est minimal (checkpoint baseline) ; un audit
  historique complet par Gitleaks reste à faire sur l’historique de livraison.
- Le jeu de données actuel est un jeu de démonstration local ; provenance,
  licence, historique d’entraînement et métriques IA restent à fournir.
- OSRM, Leaflet et OR-Tools ne sont pas encore intégrés dans le code observé.
- La limitation de connexion est locale au processus ; elle ne constitue pas
  encore une limite distribuée multi-instance.
- `pip-audit` n’est pas installé : l’audit des vulnérabilités Python reste à
  exécuter dans un environnement outillé.
- Les données MongoDB n’ont pas été supprimées ni réinitialisées. Toute recette
  destructive ou restauration doit rester explicitement séparée de la
  démonstration courante.
