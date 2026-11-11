# RouteWise — Mission du membre A

Version du 7 novembre 2026. Données, prédiction, authentification et interfaces responsable/client. Le membre B relit et contrôle ce lot.

## 1. Cadrage et préparation

- [ ] Lire le cahier des charges et les deux missions.
- [ ] Valider les contrats communs avec B avant de développer séparément.
- [ ] Initialiser React et les vues par rôle.
- [ ] Définir les exemples de réponses API avec B pour travailler sur les écrans.
- [ ] Auditer dès le départ les historiques de trajets réellement disponibles.

## 2. Authentification et protection des routes

- [ ] Implémenter inscription client, connexion, session courante et déconnexion dans FastAPI.
- [ ] Fournir une procédure locale contrôlée pour créer le premier responsable avec secret fourni à l’exécution.
- [ ] Refuser tout rôle privilégié fourni lors de l’inscription. Réserver la création des chauffeurs au responsable.
- [ ] Hacher les mots de passe avec Argon2id via une bibliothèque maintenue. Point de départ OWASP m=19456 KiB, t=2, p=1 à mesurer sur la machine cible.
- [ ] Ne retourner ni mot de passe ni empreinte dans les réponses. Exclure ces données des logs.
- [ ] Générer des identifiants de session aléatoires robustes et stocker leur empreinte côté serveur.
- [ ] Configurer expiration, révocation et renouvellement à la connexion. Cookie HttpOnly, Secure en HTTPS et SameSite adapté.
- [ ] Implémenter CSRF pour les écritures et les parcours d’authentification concernés. Aucun secret de session dans localStorage.
- [ ] Fournir à B les dépendances FastAPI de session obligatoire et de contrôle de rôle.
- [ ] Utiliser des messages d’échec génériques et intégrer la limitation des connexions fournie par B.
- [ ] Tester 401 sans session, après expiration et après déconnexion. Tester 403 pour client/chauffeur sur les routes responsable.

## 3. Préparation des données et modèle IA

- [ ] Documenter provenance, licence, villes, périodes, unités et qualité des données.
- [ ] Rechercher origine, destination, heure de départ, distance routière et durée observée.
- [ ] Séparer historique d’entraînement et commandes de démonstration. Identifier explicitement les simulations.
- [ ] Nettoyer doublons et valeurs incohérentes. Construire les variables connues au moment du départ.
- [ ] Séparer chronologiquement entraînement, validation et test. Ajuster le prétraitement sur l’entraînement uniquement.
- [ ] Comparer une référence simple au modèle de régression et à la prédiction de quantile.
- [ ] Mesurer MAE en minutes, perte quantile et couverture du 90e percentile. Analyser les erreurs par période et zone si les effectifs le permettent.
- [ ] Exporter modèle, variables, paramètres, version du dataset et résultats reproductibles.
- [ ] Fournir le service de prédiction avec contrat et repli définis avec B.
- [ ] Charger uniquement des artefacts de modèle produits et approuvés par l’équipe.
- [ ] Tester données invalides, modèle absent et zones peu documentées.
- [ ] Analyser avec B l’effet des prédictions sur ponctualité, retards et kilomètres.

## 4. Interfaces responsable et client

- [ ] Client : saisir produits, quantités, adresse et créneau.
- [ ] Client : consulter uniquement ses commandes, leur statut et leur horaire estimé.
- [ ] Responsable : carte filtrée par ville, dépôt et date.
- [ ] Responsable : stocks physiques/réservés/disponibles, commandes et flotte.
- [ ] Responsable : alertes IA, incidents et comparaison plan actuel/proposé.
- [ ] Responsable : validation d’une tournée ou d’un secours et visualisation du délai de récupération.
- [ ] Afficher indicateurs de ponctualité, retards, distance, véhicules et commandes non servies.
- [ ] Distinguer prévisions et observations, positions simulées et réelles, avec horodatage.
- [ ] Protéger contre XSS dans tous les champs utilisateur et les popups Leaflet. Utiliser du texte et éviter les insertions HTML brutes.
- [ ] Définir et tester une CSP avec B. Vérifier sa compatibilité avec la carte.
- [ ] Garder les clés privées côté serveur. Considérer toute variable VITE_* comme publique.

## 5. Recette et livraison du lot A

- [ ] Changer un identifiant de commande ne permet pas de lire celle d’un autre client.
- [ ] Modifier un rôle dans une requête ne donne aucun privilège.
- [ ] Une écriture sans protection CSRF correcte est refusée.
- [ ] Une charge XSS dans nom, adresse ou incident reste du texte.
- [ ] Une session révoquée ne fonctionne plus.
- [ ] Supprimer les dépendances frontend/ML inutilisées, examiner npm audit et pip-audit avec B.
- [ ] Relire les contrôles API, MongoDB, secrets et concurrence du lot B.
- [ ] Livrer notebooks, modèle, résultats réels, écrans intégrés et contribution au rapport.

## Échanges avec B

À recevoir : schémas DB, API logistique, matrices routières, états des incidents et secours, politique des limites API.
À transmettre : session/rôles/CSRF, service de prédiction, jeu d’évaluation et interfaces responsable/client.


## Contrats communs à valider ensemble

- Une application FastAPI, React responsive, MongoDB avec PyMongo, OR-Tools, OSRM, pandas et scikit-learn.
- Villes et dépôts configurables au Maroc. Démonstration Casablanca et Rabat. Une commande provient d’un seul dépôt.
- Capacité initiale en colis homogènes. Créneaux portant sur le début du service. Coûts et durées de service configurables.
- Horaires stockés en UTC et affichés dans Africa/Casablanca. Unités et format de coordonnées communs.
- Identifiants et schémas des utilisateurs, dépôts, produits, stocks, commandes, véhicules, tournées, incidents et secours définis ensemble.
- Contrats API /auth, /orders, /stocks, /depots, /vehicles, /routes, /incidents et /rescue-missions.
- Stock disponible = physique moins réservé. Au chargement, réduire le physique et la réservation dans une opération cohérente.
- Sessions serveur révocables. Cookie HttpOnly, Secure en HTTPS et SameSite adapté. Protection CSRF sur les écritures concernées. A fournit les dépendances de session et de rôle, B les applique à ses routes.
- Inscription publique réservée aux clients. Responsable provisionné par une procédure contrôlée. Chauffeurs créés par le responsable.
- Client limité à ses commandes. Chauffeur limité à ses missions. Responsable national pour le prototype.
- Opérations de réservation multi-produits, affectation des secours et transfert de colis cohérentes sous concurrence, répétition et échec partiel.
- B configure un replica set MongoDB local lorsque des transactions multi-documents sont utilisées.
- Contrat du modèle avec version, variables disponibles au départ, durée médiane et 90e percentile. Repli explicite sur les durées de référence.
- GPS et incidents simulés pour la première démonstration. Historique d’entraînement distinct des commandes fictives.
- Chemins suggérés : backend/app/{core,auth,logistics,optimization,prediction}, frontend/src/features/{auth,responsable,client,chauffeur}, notebooks, data, tests et docs. Adapter au dépôt existant.

## Ordre commun sur sept semaines

| Semaine | Résultat |
|---|---|
| 1 | Contrats, socle technique, audit des données IA et jeu multi-dépôts |
| 2 | Authentification et premier parcours commande-stock-dashboard |
| 3 | Matrices routières, affectation et tournées de référence |
| 4 | Prédiction et comparaison initiale des stratégies |
| 5 | Intégration des interfaces, suivi et alertes |
| 6 | Panne, secours, recette métier et sécurité |
| 7 | Corrections, documentation et démonstration reproductible |

## Premier jalon commun

Une session valide permet au client de créer une commande. Un dépôt est sélectionné, les quantités sont réservées et la commande apparaît sur le dashboard. Un autre client ne peut pas y accéder. Les réservations concurrentes et les confirmations répétées sont vérifiées.

## Règle de livraison commune

Chaque membre relit le lot de l’autre. Enregistrer les commandes exécutées et leurs résultats réels. Signaler les tests non exécutés. Documenter les données simulées et les limites géographiques du modèle. Vérifier installation depuis un environnement propre, restauration MongoDB et scénario complet avant livraison. Chaque membre doit pouvoir expliquer son code et ses résultats.

## Consigne à joindre dans Copilot ou Codex

Lis ce fichier et inspecte le dépôt avant de modifier le code. Applique les tâches du membre concerné dans l’ordre, en réutilisant les composants existants. Commence par le premier jalon commun. Pour chaque étape, implémente, vérifie et explique les fichiers modifiés, les résultats réels et les limites. Coordonne les changements aux fichiers partagés avec l’autre membre. Ne révèle aucun secret et signale les vérifications non exécutées. La sécurité doit être prouvée par les contrôles décrits.

## Références de sécurité

- https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html
- https://www.mongodb.com/docs/manual/administration/security-checklist/
- https://github.com/gitleaks/gitleaks

