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
- Separation chronologique verifiee : train `36`, validation `12`, test `12`.
  Les variables utilisees avant prediction sont ville origine, ville
  destination, heure et distance.
- Reference : mediane historique et P90 historique.
- Modele : `GradientBoostingRegressor`, entraine sur train + validation apres
  separation temporelle, evalue sur test. Le P90 est estime par une regression
  quantile.
- Evaluation locale actuelle sur ce jeu simule :
  - reference : MAE `54.67` min, retard cumule `462.0` min, P90 coverage
    `0.917`, distance `1283.0` km ;
  - modele : MAE `5.8` min, retard cumule `69.65` min, P90 coverage `0.5`,
    perte pinball P90 `3.04`, distance `1283.0` km ;
  - delta modele - reference : retard `-392.35` min, distance `0.0` km.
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
| `python -m pytest -q` | `12 passed`, 3 avertissements OR-Tools Swig |
| `npm run lint` | OK lors du dernier build verifie |
| `npm run build` | OK lors du dernier build verifie |
| `pip-audit` | 0 vulnerabilite connue |
| `npm audit --omit=dev` | 0 vulnerabilite runtime |
| evaluation prediction | OK, metriques ci-dessus |
| contrainte temporelle OR-Tools | OK sur cas faisable ; fenetre impossible refusee |

Recettes HTTP sur la base dediee deja executees : client A/B, idempotence,
isolement, annulation, reservation, chargement, depart, livraison, flotte,
chauffeur, incident, proposition de secours, approbation, transfert, plan de
tournee et publication idempotente. La recette navigateur complete des trois
acteurs et le test de concurrence multi-processus restent a rejouer apres les
dernieres modifications du solveur et du secours.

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
- Gitleaks n'est pas encore installe dans l'environnement. Le scan regex des
  fichiers suivis/stages n'a detecte aucun motif de cle privee, cle AWS ou URI
  Mongo avec secret ; le scan Gitleaks des fichiers et de l'historique reste a
  executer avec le binaire officiel.

## Limites restantes

- La matrice et les trajets sont simules ; aucune integration OSRM ni mesure
  GPS reelle n'est revendiquee.
- La limitation est en memoire de processus et ne remplace pas un rate limit
  distribue.
- Les tests de concurrence lourds, le scan Gitleaks officiel et la recette
  navigateur post-corrections restent a executer.
- Le solveur est borne a un vehicule par plan et a une matrice locale ; la
  planification multi-vehicules et le repliage avance restent a developper.
- Aucun resultat IA ne doit etre generalise a toutes les villes du Maroc.
