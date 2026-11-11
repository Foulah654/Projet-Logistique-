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

## Jalon 1 — cycle de vie client et stock

### Implémenté

- Idempotence de création d’une commande conservée et isolée par identifiant
  client : même demande → même commande, même identifiant réutilisé avec un
  contenu différent → conflit `409`.
- Annulation client autorisée seulement avant chargement. Une commande
  réservée libère sa réservation dans la même transaction MongoDB que le
  changement de statut `cancelled`.
- Chargement responsable atomique : le stock physique et la réservation sont
  décrémentés ensemble, une répétition ne déplace pas le stock une seconde
  fois.
- Départ puis livraison protégés par transitions serveur :
  `stock_reserved → loaded → in_transit → delivered`. Les répétitions sont
  idempotentes et les transitions hors séquence sont refusées.
- Historique client conserve les commandes du seul utilisateur connecté et
  l’interface expose l’annulation avant chargement.

### Recette dédiée réellement exécutée

Une base MongoDB séparée `routewise_test_jalon1` a été créée avec le même
utilisateur applicatif, puis utilisée par une instance FastAPI temporaire sur
le port `8001`. La base de démonstration n’a pas été utilisée pour les écritures
de recette.

- Client A : inscription, connexion, création d’une commande et répétition
  exacte (`200`, sans doublon).
- Même identifiant avec quantité différente : `409`.
- Client B : historique vide (`0` commande) pour la commande de A.
- Affectation de 2 unités : réservation `+2`; annulation : retour exact à la
  valeur initiale et statut `cancelled`.
- Deux chargements, deux départs et deux livraisons : statuts observés
  `loaded, loaded, in_transit, in_transit, delivered, delivered`.
- Après chargement, l’annulation n’est pas autorisée ; le stock physique n’a
  été décrémenté qu’une fois et la réservation finale est `0`.

Les valeurs et identifiants de test ne sont pas des données de démonstration
et ne doivent pas être présentés au jury comme des résultats métier.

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
- Le jalon 1 est validé sur la base dédiée ; une recette équivalente avec les
  comptes réels de démonstration n’a volontairement pas été exécutée pour ne
  pas modifier leurs commandes ou réservations.

## Jalon 2 — flotte et espace chauffeur, socle opérationnel

### Implémenté

- Provisionnement des comptes chauffeur réservé au responsable ; le rôle ne
  vient jamais de l’inscription publique.
- Création de véhicules avec dépôt, capacité et zones desservies, attribution
  d’un chauffeur actif et refus d’accès flotte pour un client.
- Attribution atomique d’une commande réservée à un véhicule compatible et à
  son chauffeur ; le chauffeur ne reçoit que ses propres missions.
- Les commandes acceptent une zone et une paire latitude/longitude optionnelle,
  avec validation serveur de la paire et des bornes géographiques.
- Espace chauffeur API : lecture des missions, chargement/départ via les
  transitions protégées, et signalement d’une panne. L’incident immobilise le
  véhicule et fait passer la commande à `incident` dans une transaction.

### Recette dédiée réellement exécutée

- Responsable : 3 véhicules initiaux, création d’un chauffeur, création d’un
  véhicule `VEH-TEST-01` et attribution réussie.
- Client : accès flotte refusé par `403`.
- Chauffeur : une mission lui est visible, chargement et départ réussissent,
  puis la panne simulée produit `incident` et le véhicule devient
  `unavailable`.

La proposition de véhicule de secours, le transfert physique des colis et la
replanification après incident ne sont pas encore implémentés.
