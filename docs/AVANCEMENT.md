# RouteWise - bilan verifie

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
