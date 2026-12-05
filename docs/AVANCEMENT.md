# RouteWise - bilan verifie

## Mise a jour du 24 novembre 2026

- Le resultat d'une tournee expose maintenant la duree totale des segments
  utilisee par le solveur (routiere, mediane ou P90) en plus de la distance et
  de la provenance du trace ; la recette couvre ce calcul.
- Le suivi d'une mission affiche une carte avec destination et position fraiche.
  Le chauffeur voit egalement la geometrie de sa tournee ; le client ne voit que
  sa destination et la position partagee, jamais les autres arrets.
- Verification locale : suite Python `151 passed, 6 skipped`, tests navigateur
  Node `6 passed`, ESLint et build Vite reussis. Les tests d'integration Mongo
  restent opt-in et n'ont pas ete relances.

## Reprise du 18 novembre 2026 : audit et integration

Les sections du 11 novembre ci-dessous constituent un historique, pas une
preuve de l'etat courant. Cette reprise a commence par `git status`, les huit
derniers commits et une lecture des API, des interfaces et de MongoDB.
Les changements deja presents (affectation, planification, projections et
styles) ont ete preserves puis integres ; ils ne sont pas attribues comme
une creation nouvelle de cette reprise.

### Diagnostic observe, sans modification des donnees

La base de demonstration contient trois commandes : une `stock_reserved`,
une `cancelled`, une `delivered`. La seule reservee n'a ni chauffeur, ni
vehicule, ni paire de coordonnees et son creneau a expire le 9 novembre.
La commande attribuee a un chauffeur est deja livree. L'absence de commande
eligible est donc justifiee par les donnees ; modifier des statuts aurait
masque le probleme. Les identifiants chauffeur Mongo ObjectId sont serialises
en chaines dans les projections ; les identifiants de commande restent ceux
produits par l'API (empreinte par client/request_id).

### Etat constate et modifications

| Domaine | Avant verification | Integration actuelle |
|---|---|---|
| Authentification et stock | Fonctionnels dans les 15 tests existants ; projection gestion deja en cours | Sessions/roles/CSRF conserves ; reservation et transitions revues en concurrence |
| Planification | Partielle : geometrie absente, matrice geodesique, IA affichee seulement | Adaptateur OSRM Table/Route configurable, cache/timeouts/erreurs, repli simulation visible ; choix road/median/P90 reellement dans le solveur |
| Eligibilite | Filtre frontend silencieux, verification serveur incomplete | Motifs par commande exposes par API et UI, depot/zone/capacite cumulee/affectation/dates controles |
| Publication | Transaction commandes seulement | Reservation transactionnelle chauffeur ET vehicule, snapshots et expiration, idempotence et conflits 409 |
| GPS | Manquant ; Permissions-Policy bloquante | Consentement, bouton chauffeur, mesures datees/precision, API propre chauffeur en mission, limitation et TTL ; geolocation=(self) |
| Suivi | Statuts sans localisation courante ni ETA propagee | Carte responsable, progression et fraicheur ; client limite a sa commande ; ETA attente/service et source explicite |
| Replanification | Manquante | Proposition depuis mesure recente/heure courante, validation responsable, colis embarques preserves, aucun mouvement de stock |
| Panne/secours | Partiels : disponibilite/capacite/position insuffisamment controlees | Couple chauffeur+vehicule, chargement total, recuperation et transfert physique, verrouillage transactionnel et notifications internes |
| Mobile | Interface responsive existante | Debordement grille/table corrige apres mesure navigateur a 390 px |

La [recette complete](RECETTE.md) et le [README](../README.md) decrivent les
commandes PowerShell, HTTPS sur telephone, OSRM et les limites IA.

### Verifications de cette reprise

- Baseline executee avant correction : **15 tests reussis**, avertissements
  SWIG/OR-Tools uniquement. Leur succes ne couvrait pas le probleme Mongo observe.
- Tests ajoutes : adaptation OSRM (ordre lon/lat, unites, cache, erreurs et
  trajets inaccessibles), integration des durees IA dans OR-Tools, sources des
  segments, autorisations GPS, positions invalides/perimees, isolation des
  simulations, fenetres impossibles et transactions ressources/secours.
- Recette API sur replica set reel : bases uniques `routewise_test_*`, creees
  separement et conservees ; aucun reset, suppression de volume ou ecriture
  des comptes/commandes de demonstration.
- Courses observees : reservation du dernier stock **200/409** ; plans
  concurrents pour meme ressource **200/409** ; repetition de meme publication
  **200/200** ; positions simultanees **200/429** ; deux replans concurrents
  publies **200/409** ; double approbation et transfert **200/200**.
- Base de premiere recette complete conservee :
  `routewise_test_20261118_231832_3c5da94c02274661a0dc3e6f53a3c8c0`.
- Nouvelle recette API executee ensuite : **5 reussis en 9,41 s**, base conservee
  `routewise_test_20261118_232357_6413c101d49d44a2b34e2ba7c8d84013`.
- Navigateur sur base test, viewport 390x844 : connexion client, creation avec
  coordonnees/creneau futur, reservation responsable, creation/association
  chauffeur, attribution, calcul du trajet marque simulation avec depot/arret,
  publication, connexion chauffeur, chargement puis depart. Aucune modification
  directe des statuts. Le debordement mesure initialement a 514 px a ete corrige.
- Lint/build frontend et diagnostics editeur executes pendant l'integration.
  Les resultats finaux apres stabilisation sont consignes plus bas dans ce bilan.

### Limites explicites

- Aucune instance OSRM regionale n'est configuree dans cet environnement : le
  protocole et les erreurs sont verifies par reponses controlees, et la recette
  navigateur utilise un repli **simulation**. Aucun trajet observe sur un vrai
  fournisseur OSRM n'est revendique. Aucune dependance publique implicite/payante.
- Pas de mesure GPS physique ni de recette sur telephone reel. Le mode mobile
  est verifie dans un navigateur redimensionne. Certificats HTTPS et pare-feu du
  telephone restent des prerequis locaux a appliquer selon le README.
- OSRM n'apporte pas de trafic en direct. L'IA reste apprise sur 60 observations
  synthetiques ; aucune garantie de couverture P90 ni de generalisation urbaine.
- L'affectation entre vehicules reste heuristique avant optimisation OR-Tools
  par vehicule ; elle peut manquer une solution globale multi-depots realisable.
- Le cache routier et certaines limites d'authentification sont locaux au
  processus. Le controle de frequence GPS est atomique dans MongoDB.
- Application web : suivi suspendu en arriere-plan, aucun suivi permanent hors
  mission, pas de promesse de GPS ecran verrouille. Aucune notification externe.

### Resultats finaux apres stabilisation

| Controle execute | Resultat |
|---|---|
| Compilation Python backend/tests/scripts | OK |
| Suite Python complete avec `ROUTEWISE_INTEGRATION=1` | **157 reussis**, 4 avertissements, 7,16 s |
| Tests Node consentement/polling/incident | **9 reussis** |
| ESLint frontend | OK |
| Build Vite frontend | OK (72 modules, 454,52 ko JS avant gzip) |
| Diagnostics editeur | Aucune erreur |
| Gitleaks sur modifications API puis frontend indexees | Aucun secret detecte |
| Integrations seules, recette complete incluse | **6 reussies**, 8,35 s ; base conservee ci-dessous |
| Navigateur 3 roles sur base test, 390x844 | Creation → reservation → affectation → plan → publication → chargement/depart → simulation → replan publie → panne sur scenario → secours autre chauffeur/vehicule → transfert → livraison finale ; OK |

Base de recette API finale explicitement conservee :
`routewise_test_20261118_233905_201f23cf781846f9b82534418ee37457`.
La suite complete cree aussi une nouvelle base unique a chaque lancement.
Les avertissements restants concernent trois classes SWIG OR-Tools et la
deprecation Starlette TestClient/httpx, sans echec.

Le navigateur client a confirme `Livree` et ses notifications de panne,
replanification et transfert, sans exposer les autres commandes. La recette
de retard significatif puis retour a une position simulee faisable est aussi
executee dans le test d'integration complet. Le navigateur a permis de corriger
le chargement initial lorsque l'onglet est masque et un attribut HTML `pattern`
incompatible avec le mode RegExp `v` des navigateurs recents.

La permission GPS ne peut pas etre accordee par l'automatisation du navigateur
integre (`Browser.grantPermissions` indisponible). Le consentement et les
callbacks sont verifies par tests JavaScript ; aucune acquisition GPS physique
ou autorisation reelle du telephone n'est revendiquee. Aucun nouveau scan de
dependances npm/pip n'est revendique pour ce jalon.

Commits locaux d'integration : `30f37c8` (API/tests), `51bba80` (interfaces),
suivis du present bilan. Les messages distinguent le travail initial
preserve des ajouts de cette reprise. Aucun push ni reecriture d'historique.

## Historique du 11 novembre 2026 (non utilise comme preuve actuelle)

Mise a jour : 11 novembre 2026. Ce document distingue les controles
effectivement executes des limites restantes. Les donnees MongoDB de
demonstration et les volumes Docker ont ete conserves.

## Checkpoints et environnement

- Checkpoints Git presents : `4f8d009`, `d024150`, `3278705`, `706d752` et
  `3f956d7`. Le dernier checkpoint couvre le socle de demonstration avant les
  corrections de ce jalon.
- Le depot ne contient aucun commit publie. Les fichiers sensibles locaux
  (`.env`, sauvegardes, cle MongoDB) restent ignores et ne sont pas recopies.
- MongoDB est utilise sur `127.0.0.1:27018`, replica set `rs0`, avec
  `replicaSet="rs0"`, `directConnection=True` et `tz_aware=True`.
- Les recettes qui modifient des donnees utilisent `routewise_test_jalon1`.
  La base de demonstration n'a pas ete reinitialisee.

## Fonctionnalites verifiees

### Client et cycle de vie

- Inscription, connexion, session HttpOnly, profil et deconnexion.
- Creation de commande avec validation des coordonnees et des creneaux.
- Idempotence par client et `request_id` : repetition identique sans doublon,
  reutilisation avec un contenu different en `409`.
- Historique limite au client connecte ; le client B ne voit pas les commandes
  du client A.
- Annulation autorisee avant chargement et liberation transactionnelle de la
  reservation.
- Transitions serveur verifiees :
  `pending_assignment -> stock_reserved -> loaded -> in_transit -> delivered`.
  Chargement, depart et livraison repetes sont idempotents. Le chargement ne
  deduit le stock physique qu'une seule fois.

### Responsable, flotte et chauffeur

- Le responsable peut creer un compte chauffeur et un vehicule avec depot,
  capacite et zones.
- Le role chauffeur n'est jamais fourni par une inscription publique.
- Une commande est attribuee a un vehicule compatible et a son chauffeur.
- Le chauffeur ne lit que ses missions. Le client obtient `403` sur les
  ressources de flotte.
- L'interface chauffeur permet lecture, chargement, depart, livraison et
  signalement d'incident.
- Une panne immobilise le vehicule et preserve les livraisons deja terminees.

### Cartographie et tournees

- Leaflet affiche les commandes geolocalisees avec des popups React, sans
  insertion HTML fournie par l'utilisateur.
- La matrice locale `demo-haversine-v1` est explicitement etiquetee comme
  simulation geodesique. OSRM n'est pas utilise dans cette version.
- OR-Tools verifie capacite, depart et retour au depot.
- Le solveur utilise maintenant une dimension `Time` avec :
  - bornes de fenetre pour chaque client ;
  - attente autorisee avant l'ouverture d'une fenetre ;
  - dix minutes de service ajoutees a l'arrivee de chaque client ;
  - borne de temps au depot et retour au depot ;
  - durees de matrice comme contraintes, pas seulement comme affichage.
- La definition commune du creneau est la fin de service : le cumul OR-Tools
  et le champ `service_completion_minutes_from_plan_start` doivent etre dans
  `[window_start, window_end]`. L'arrivee precede le service de 10 minutes.
  Une fenetre impossible produit une erreur de planification.
- La publication est transactionnelle, idempotente et refuse un plan perime.
  Les commandes non servies repondent avec un motif.
- `POST /routes/plan` accepte maintenant `vehicle_codes`. Les commandes sont
  reparties entre vehicules compatibles par depot, zone et capacite ; chaque
  vehicule obtient sa route et les routes du plan sont publiees dans une seule
  transaction. Une recette reelle a produit 2 routes, 0 commande non servie,
  puis deux publications du meme plan ont retourne HTTP 200 sans doublon.

### Panne et secours

- La proposition de secours derive toutes les commandes encore a bord du
  vehicule en panne dans les statuts `loaded`, `in_transit` ou `incident`.
- Les commandes deja `delivered` sont exclues et ne sont pas modifiees.
- Une proposition exige un vehicule et un chauffeur compatibles, calcule le
  deplacement jusqu'au lieu de panne et ajoute le temps de transfert physique.
- Approbation puis transfert sont transactionnels et repetables.
- Le transfert change chauffeur et vehicule sans deduire une seconde fois le
  stock. Aucun secours n'est propose si aucune ressource compatible n'existe.

## IA et donnees

- `data/simulated_travel_history.csv` contient 60 lignes synthetiques sur
  Casablanca, Rabat, Kenitra, El Jadida et Marrakech, avec heures de depart,
  distances et dates sur trois mois. La provenance et la limite de simulation
  sont documentees dans `data/README.md`.
- Separation chronologique verifiee : train `36`, calibration/validation `12`,
  test `12`. Le modele est ajuste une seule fois sur train. Sa correction P90
  est calculee sur validation, puis ce meme modele et cette correction sont
  evalues sur test ; il n'y a pas de reutilisation train+validation avec une
  ancienne correction.
  Les variables utilisees avant prediction sont ville origine, ville
  destination, heure et distance.
- Reference : mediane historique et P90 historique.
- Modele : `GradientBoostingRegressor`, entraine sur train puis evalue sur
  test. Le P90 est estime par regression quantile entrainee sur train puis
  corrige par le maximum des residus de validation. Le test n'est pas utilise
  pour regler cette correction.
- Evaluation locale actuelle sur ce jeu simule :
  - reference : MAE `55.0` min, sous-estimation cumulee des durees
    `476.0` min, couverture empirique du P90 `0.917`, distance historique
    interurbaine `1283.0` km ;
  - modele calibre : MAE `6.56` min, sous-estimation cumulee des durees
    `78.76` min, couverture empirique du P90 `0.917`, perte pinball P90 `2.61`,
    distance historique `1283.0` km ;
  - delta modele - reference : sous-estimation `-397.24` min. La distance ne
    depend pas du predicteur dans cette evaluation.
- La couverture de validation apres correction est `1.0`, avec une correction
  de `10.93` minutes. Cette valeur prudente illustre la faiblesse de seulement
  12 observations de validation sur 60. La sous-estimation cumulee des durees
  signifie `sum(max(duree_reelle - mediane_predite, 0))`. La couverture
  empirique du P90 signifie `proportion(duree_reelle <= P90 predit)` ; ce n'est
  pas une garantie statistique hors de cet echantillon.
- L'evaluation de planification `/prediction/routing-evaluation` reutilise le
  meme solveur et les memes 12 trajets, avec les memes durees realisees pour
  baseline et modele. Chaque trajet interurbain est un plan independant a un
  arret : aucune duree interurbaine n'est appliquee a un deplacement local
  entre arrets non observe. La fenetre simulee est `60..300` minutes, le
  service dure 10 minutes et le vrai retard est
  `max(fin_de_service - fin_de_creneau, 0)`. Resultats sur les 12 commandes :
  baseline, `12/12` servies, `11/12` livrees a l'heure, taux global `11/12`,
  retard reel total `45.0` minutes, distance geodesique aller-retour
  `2313.76` km (`1156.88` km aller). Modele calibre, `11/12` servies,
  `11/11` des servies a l'heure, mais taux global `11/12` car l'ordre non
  servi n'est pas ponctuel, distance aller-retour `1874.59` km (`937.29` km
  aller), attente `11` minutes et retard reel total `0`.
- Les `1283.0` km sont la somme des distances synthetiques aller simple du
  test historique. Les `5.18` km de l'ancien bilan etaient une petite
  tournee locale de points Casablanca ; ils ne sont pas comparables aux
  trajets interurbains et ne sont plus utilises dans cette evaluation.
- Ces chiffres sont simules, locaux et non representatifs du Maroc. Les
  distances de route sont recalculees uniquement pour les commandes servies ;
  le trajet de l'ordre non servi est exclu. La comparaison utilise les memes
  commandes, matrices et durees realisees, mais ne mesure pas une performance
  GPS reelle.
- Les 12 plans a un arret servent d'evaluation de faisabilite temporelle.
  Un scenario multi-arrets reproductible est aussi retourne par le meme
  endpoint : 4 commandes locales, 1 vehicule, retour depot, `5.531` km dans
  la matrice geodesique simulee et fins de service `[40, 52, 63, 75]` minutes.
- Repli explicite : mediane historique, puis distance / 35 km/h avec marge si
  le modele est indisponible.

## Tests executes


Commandes executees dans `.venv` :

| Controle | Resultat |
|---|---|
| `python -m compileall -q backend tests` | OK |
| `python -m pytest -q` | `15 passed`, 3 avertissements OR-Tools Swig |
| `npm run lint` | OK lors du dernier build verifie |
| `npm run build` | OK lors du dernier build verifie |
| `pip-audit` | 0 vulnerabilite connue |
| `npm audit --omit=dev` | 0 vulnerabilite runtime |
| evaluation prediction | OK, metriques ci-dessus |
| contrainte temporelle OR-Tools | OK sur cas faisable ; fenetre impossible refusee |

Recette navigateur executee sur `routewise_test_jalon1` : inscription et
commande client, affectation et planification responsable, chargement/depart
chauffeur, panne, creation et approbation du secours, transfert, connexion du
chauffeur de secours et livraison finale `delivered`. Le plan a expose
`time_window_enforced=true`, puis a ete publie avec HTTP 200.

Recette de concurrence executee par plusieurs processus avec
`scripts/verify_concurrency.py` sur la meme base dediee : sur une derniere
unite, deux affectations concurrentes ont donne une seule reservation et une
erreur `409`, avec stock `reserved=1`, `physical=1`. Deux publications
concurrentes ont toutes deux ete idempotentes en `200`, sans double route.
Deux transferts concurrents ont tous deux retourne `200`, avec une seule
mission transferee et une seule commande `in_transit`.

## Securite et livraison

- Argon2id, sessions stockees par empreinte, expiration et suppression a la
  deconnexion sont en place.
- Les ecritures exigent `X-RouteWise-Request: 1` et une origine autorisee.
- Limite locale de 10 tentatives de connexion par minute et de 60 ecritures
  par minute et par IP/route ajoutee. Elle n'est pas distribuee entre plusieurs
  instances.
- En-tetes verifies sur une instance fraiche : CSP, `nosniff`, `DENY`,
  `Referrer-Policy` et `Permissions-Policy`.
- Le mode local utilise `COOKIE_SECURE=False` pour HTTP. Un deploiement HTTPS
  doit utiliser une configuration separee avec cookie Secure, secrets externes,
  debug et reload desactives. Aucun deploiement public n'a ete effectue.
- `npm audit` complet signale encore quatre alertes moderees dans des outils
  ESLint/minimatch de developpement. Le correctif automatique impose une
  rupture majeure et n'a pas ete applique.
- Gitleaks 8.30.1 a ete installe localement avec winget. Les scans Gitleaks
  des fichiers et de l'historique ont termine avec `no leaks found`.

## Limites restantes

- La matrice et les trajets sont simules ; aucune integration OSRM ni mesure
  GPS reelle n'est revendiquee.
- La limitation est en memoire de processus et ne remplace pas un rate limit
  distribue.
- L'affectation multi-vehicules est heuristique avant l'optimisation de chaque
  route ; une optimisation globale multi-depots reste possible.
- Aucun resultat IA ne doit etre generalise a toutes les villes du Maroc.
