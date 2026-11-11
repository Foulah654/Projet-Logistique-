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
  - dix minutes de service dans le transit apres chaque arret ;
  - borne de temps au depot et retour au depot ;
  - durees de matrice comme contraintes, pas seulement comme affichage.
- Chaque arret expose `time_window_enforced`, la fenetre, le debut de plan et
  l'arrivee calculee par la dimension OR-Tools. Une fenetre impossible produit
  une erreur de planification.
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
  test `12`. Le modele de calibration est ajuste sur train, la correction P90
  est calculee sur validation, puis le modele final est ajuste sur train +
  validation ; le test n'intervient qu'une seule fois dans la mesure finale.
  Les variables utilisees avant prediction sont ville origine, ville
  destination, heure et distance.
- Reference : mediane historique et P90 historique.
- Modele : `GradientBoostingRegressor`, entraine sur train + validation apres
  separation temporelle, evalue sur test. Le P90 est estime par regression
  quantile puis corrige par le maximum des residus de validation entrainee sur
  train. Le test n'est pas utilise pour regler cette correction.
- Evaluation locale actuelle sur ce jeu simule :
  - reference : MAE `54.67` min, sous-estimation cumulee des durees
    `462.0` min, couverture empirique du P90 `0.917`, distance historique
    interurbaine `1283.0` km ;
  - modele calibre : MAE `5.8` min, sous-estimation cumulee des durees
    `69.65` min, couverture empirique du P90 `1.0`, perte pinball P90 `2.31`,
    distance historique `1283.0` km ;
  - delta modele - reference : sous-estimation `-392.35` min. La distance ne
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
  `max(fin_de_service - fin_de_creneau, 0)`.
- Resultat de simulation de tournees : baseline, 12 servis, 0 non servi,
  couverture P90 `0.917`, livraisons a l'heure `0.917`, vrai retard cumule
  `45.0` minutes, attente `0`, distance geodesique aller-retour `2313.76` km
  (`1156.88` km aller). Modele calibre, 11 servis, 1 non servi car la duree
  predite depasse la fenetre, couverture P90 `1.0`, livraisons a l'heure parmi
  les servis `1.0`, vrai retard `0`, attente `11` minutes, meme distance par
  plan servi.
- Les `1283.0` km sont la somme des distances synthetiques aller simple du
  test historique. Les `5.18` km de l'ancien bilan etaient une petite
  tournee locale de points Casablanca ; ils ne sont pas comparables aux
  trajets interurbains et ne sont plus utilises dans cette evaluation.
- Ces chiffres sont simules, locaux et non representatifs du Maroc. La
  distance ne change pas ici car l'evaluation compare la prediction sur les
  memes trajets, sans pretendre mesurer une optimisation de route.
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
