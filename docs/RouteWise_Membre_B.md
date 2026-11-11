# RouteWise — Mission du membre B

Version du 7 novembre 2026. Optimisation, opérations logistiques, MongoDB, infrastructure et interface chauffeur. Le membre A relit et contrôle ce lot.

## 1. Cadrage et socle technique

- [ ] Lire le cahier des charges et les deux missions.
- [ ] Valider les contrats communs avec A.
- [ ] Initialiser FastAPI, configuration par environnement et MongoDB.
- [ ] Préparer deux dépôts, leurs produits, stocks, véhicules et commandes.
- [ ] Fournir contrats et exemples API pour débloquer les interfaces d’A.
- [ ] Préparer une installation locale reproductible avec secrets propres à chaque machine.

## 2. Secrets et configuration de livraison

- [ ] Variables sensibles côté serveur. Exclure .env, clés, sauvegardes et fichiers temporaires de Git.
- [ ] Fournir .env.example avec valeurs fictives uniquement.
- [ ] Exclure secrets et données sensibles des logs, erreurs, bundles et images de déploiement.
- [ ] Refuser une configuration de livraison avec secrets requis absents ou valeurs par défaut dangereuses.
- [ ] Scanner les fichiers et l’historique Git, avec branches concernées, via Gitleaks. Ajouter contrôle avant commit et en CI.
- [ ] Révoquer ou renouveler tout secret exposé avant le nettoyage de l’historique.
- [ ] Désactiver debug et reload en livraison. Restreindre documentation API et outils d’administration.
- [ ] Configurer HTTPS pour le partage réseau, CORS explicite et en-têtes de sécurité.
- [ ] Finaliser CSP, cookies et contrôle CSRF avec A. Faire confiance uniquement aux proxys configurés.

## 3. MongoDB et logique métier

- [ ] Activer authentification, réseau restreint et compte applicatif à privilèges limités.
- [ ] Utiliser TLS pour les connexions réseau hors machine locale. MongoDB est accessible au backend.
- [ ] Préparer un replica set lorsque les réservations utilisent des transactions multi-documents.
- [ ] Définir index, unicité dépôt/produit, numéros de commande et clés d’idempotence.
- [ ] Valider les champs Pydantic et construire les filtres explicitement. Refuser les opérateurs MongoDB provenant des entrées utilisateur.
- [ ] Implémenter affectation du dépôt et réservation multi-produits cohérente sous concurrence et échec partiel.
- [ ] Gérer chargement, annulation avant chargement et confirmations répétées sans double mouvement de stock.
- [ ] Appliquer les dépendances session/rôle d’A à chaque route et contrôler la propriété de chaque ressource.
- [ ] Vérifier les transitions autorisées côté serveur et refuser les changements hors séquence.
- [ ] Sauvegarder et restaurer réellement un jeu de test.

## 4. Matrices et moteur d’optimisation

- [ ] Configurer villes, zones et dépôts par données.
- [ ] Construire les matrices routières et documenter provenance, version et unités.
- [ ] Implémenter le VRP avec capacités, créneaux, durées de service, horaires et retour au dépôt.
- [ ] Définir coûts configurables et traitement explicite des commandes non servies.
- [ ] Documenter le choix initial du dépôt et l’optimisation des tournées.
- [ ] Construire une référence simple et enregistrer les résultats.
- [ ] Intégrer les prédictions d’A en conservant les autres règles pour la comparaison.
- [ ] Gérer délai maximal du solveur, absence de solution et repli si le modèle est indisponible.
- [ ] Replanifier depuis positions et horaires courants, conserver arrêts terminés et affectations des colis embarqués.
- [ ] Versionner les plans et refuser la publication d’un plan devenu périmé.
- [ ] Rejouer les mêmes durées observées ou simulées pour comparer ponctualité, retard, distance, coût, flotte et temps de calcul.

## 5. Chauffeur et secours après panne

- [ ] Vue mobile web avec chargement, arrêts et confirmations.
- [ ] Simuler les positions et enregistrer leurs horodatages.
- [ ] Autoriser le signalement d’une panne par le chauffeur affecté.
- [ ] Créer l’incident, rendre le véhicule indisponible et alerter le responsable via l’API.
- [ ] Rechercher véhicule et chauffeur disponibles et compatibles avec tout le chargement restant.
- [ ] Calculer trajet de récupération, temps de transfert, nouvelle tournée et retour au dépôt.
- [ ] Soumettre la proposition au responsable avant publication.
- [ ] Réserver le secours sans double affectation concurrente.
- [ ] Confirmer physiquement le transfert une seule fois, avec acteurs et horaires.
- [ ] Changer l’affectation des colis sans nouvelle déduction du stock dépôt.
- [ ] Afficher commandes bloquées et créneaux compromis si aucun secours adapté n’existe.
- [ ] Actualiser les informations exposées au dashboard et au suivi client.

## 6. Limitation des ressources et livraison

- [ ] Limiter connexion selon compte et IP, et définir des quotas pour commandes et solveur.
- [ ] Utiliser un compteur partagé avec plusieurs processus. Documenter et tester toute limite locale à processus unique.
- [ ] Limiter taille des requêtes, pagination, durée des appels externes et concurrence des calculs.
- [ ] Retourner 429 pour dépassement. Vérifier le traitement des proxys pour éviter le contournement des limites.
- [ ] Produire des erreurs sans traces internes ni secrets.
- [ ] Tester double réservation, échec partiel, double affectation de secours et transfert répété.
- [ ] Tester un chauffeur modifiant une livraison d’un autre et un client modifiant un stock.
- [ ] Supprimer les dépendances inutilisées, verrouiller les versions et examiner pip-audit/npm audit.
- [ ] Relire authentification et protections XSS d’A.
- [ ] Livrer guide d’installation/restauration, configuration, résultats solveur, scénario complet et contribution au rapport.

## Échanges avec A

À recevoir : session/rôles/CSRF, service de prédiction et repli, données d’évaluation, interfaces responsable/client.
À transmettre : API métier, données de démonstration, matrices, résultats des tournées, incidents, secours et politique des quotas.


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

