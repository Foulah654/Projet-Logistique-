# RouteWise

RouteWise est une demonstration locale de coordination de depots, stocks,
vehicules, chauffeurs et livraisons pour le PFA IA & Data de l'EMSI.

## Prerequis

- Windows PowerShell
- Python 3.11 avec `.venv`
- Node.js/npm
- Docker Desktop avec Compose

Les secrets restent dans `.env` local. Ne jamais les copier dans un commit,
le chat ou le bundle frontend.

## Demarrage local

```powershell
docker compose up -d
& .\.venv\Scripts\python.exe -m backend.seed
& .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Dans une seconde console :

```powershell
Set-Location frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Ouvrir `http://127.0.0.1:5173`. Le proxy Vite envoie `/api` vers FastAPI.
Pour arreter sans supprimer les donnees : `Ctrl+C`, puis
`docker compose stop`. Ne jamais utiliser `docker compose down -v`.

Le responsable initial est cree separement, a la demande, avec :

```powershell
& .\.venv\Scripts\python.exe -m backend.create_admin
```

## Scenario reproductible

La [recette detaillee](docs/RECETTE.md) fournit les commandes PowerShell de la
base de test et le parcours commande → trajet → GPS/simulation → retard →
replanification → panne → secours → livraison.

1. Dans l'interface, inscrire un client, se connecter et creer une commande
   Casablanca avec zone, coordonnees et creneau futur.
2. Dans une session responsable, affecter la commande au depot, provisionner
   un chauffeur et un vehicule, puis attribuer la commande.
3. Utiliser `POST /routes/plan` avec `vehicle_codes` pour proposer une tournee
   multi-vehicules (ou l'interface Planification). Chaque vehicule respecte son depot, sa zone, sa capacite
   et les fenetres horaires. Les commandes non servies contiennent un motif.
4. Publier le plan avec `POST /routes/{plan_id}/publish`. La publication est
   transactionnelle et repetable.
5. Dans l'espace chauffeur, charger puis demarrer la mission. Signaler une
   panne ; le responsable propose, approuve et transfere le secours.
6. Connecter le chauffeur de secours et confirmer la livraison. Le transfert
   conserve les livraisons terminees et ne deduit pas le stock une seconde fois.

Les routes de gestion de flotte et de secours sont accessibles au responsable ;
l'espace chauffeur ne retourne que les missions du chauffeur connecte.

## IA et evaluation

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
```

Le jeu `data/simulated_travel_history.csv` contient 60 observations synthetiques.
Le decoupage est chronologique 36/12/12. Le modele utilise train pour
l'apprentissage, validation pour la correction P90 et test uniquement pour la
mesure finale. L'endpoint responsable `/api/prediction/evaluation` compare la
mediane de reference et Gradient Boosting. `/api/prediction/routing-evaluation`
compare ensuite les deux politiques dans le meme solveur sur les memes
commandes, ressources et matrice.

Le modele est entraine uniquement sur les 36 lignes train. Le P90 est corrige
par le maximum du residu sur les 12 lignes de validation, puis le meme modele
et la meme correction sont evalues sur les 12 lignes test. Avec seulement 12
lignes de validation, cette calibration est volontairement prudente et peut
etre instable. La couverture empirique du P90 est la proportion des durees
realisees inferieures ou egales au P90 predit ; elle ne constitue pas une
garantie statistique. Le test ne sert jamais a regler le modele.

L'evaluation de tournees execute les memes plans baseline et modele avec les
memes durees realisees, calcule attente, arrivee, service et fin de creneau.
Le creneau est defini sur la fin de service (arrivee + 10 minutes), et cette
definition est appliquee par OR-Tools et par l'evaluation. Les 12 plans a un
arret mesurent la faisabilite temporelle ; l'endpoint retourne aussi un
scenario local multi-arrets reproductible de 4 commandes avec retour au depot.
Les 1 283 km du test sont des distances interurbaines synthetiques aller
simple ; ils ne doivent pas etre compares aux 5,18 km de l'ancien exemple
local Casablanca. Les trajets interurbains et la demonstration locale sont
des scenarios distincts.

## Verification livraison

```powershell
& .\.venv\Scripts\python.exe -m compileall -q backend tests
& .\.venv\Scripts\python.exe -m pytest -q
Set-Location frontend
npm run lint
npm run build
npm audit --omit=dev
```

Gitleaks doit etre lance sur les fichiers et l'historique. Les recettes qui
modifient MongoDB utilisent une base dediee, par exemple
`routewise_test_jalon1`, jamais la base de demonstration. Aucun deploiement
public n'est prevu.

## Limites

Les observations IA restent synthetiques. Le routage utilise OSRM si configure,
sinon un repli geodesique explicitement marque simulation. Les metriques ne representent pas toutes les villes du
Maroc. La limitation API est locale au processus. Le solveur multi-vehicules
reste une affectation heuristique avant OR-Tools, avec une matrice locale ; une
optimisation globale multi-depots plus riche reste possible.

## Routage routier et configuration

Ajouter dans le `.env` local (sans changer les secrets Mongo existants) :

```dotenv
OSRM_BASE_URL=http://127.0.0.1:5000
OSRM_TIMEOUT_SECONDS=5
OSRM_CACHE_SECONDS=300
ROUTING_ALLOW_SIMULATION=true
COOKIE_SECURE=false
ROUTEWISE_ALLOWED_ORIGINS=http://localhost:5173
TRACKING_TTL_SECONDS=120
TRACKING_MIN_INTERVAL_SECONDS=10
TRACKING_POLL_INTERVAL_SECONDS=15
TRACKING_SIMULATION_TTL_SECONDS=1800
TRACKING_REPLAN_LATE_MINUTES=10
```

Laisser `OSRM_BASE_URL` vide pour une demonstration **simulation**. Aucun
serveur public n'est choisi automatiquement, aucun abonnement n'est cree.
Utiliser son instance OSRM avec des donnees OpenStreetMap adaptees a la region,
ou un fournisseur explicitement choisi selon ses conditions, quotas et garanties.
Le serveur de demonstration public OSRM n'offre aucune garantie de disponibilite
et ne doit pas devenir une dependance de production. Consulter
[OSRM](https://project-osrm.org/docs/v5.24.0/api/), sa licence BSD-2-Clause et
[OpenStreetMap](https://www.openstreetmap.org/copyright) (attribution/ODbL).
Les tuiles OSM ont aussi une [politique d'usage](https://operations.osmfoundation.org/policies/tiles/).

Le profil est `driving` (voiture, pas contraintes poids lourd). Le backend
appelle Table pour les metres/minutes et Route pour la geometrie GeoJSON,
depart/arrets/retour inclus. OSRM attend longitude,latitude ; Leaflet affiche
latitude,longitude. Cache en memoire limite a 128 reponses, TTL configurable,
100 points maximum pour OSRM Table et reponses bornees a 8 Mo. Un timeout,
une matrice incomplete ou un trajet inaccessible produit une erreur explicite
ou un repli marque simulation selon `ROUTING_ALLOW_SIMULATION`.
Pour refuser tout calcul simule, mettre cette option a `false`.

`duration_policy=road|median|p90` choisit la reference routiere ou les predictions
IA synthetiques dans les contraintes OR-Tools. Les predictions utilisent
l'origine du segment, sa destination, sa distance et son heure de depart au Maroc.
Pour l'IA, les heures sont stabilisees par iterations bornees ; sinon le plan
est refuse. Le creneau borne la **fin du service** (10 minutes par arret),
attente et retour au depot inclus. Aucun de ces modes ne fournit du trafic reel.
La capacite est la somme `quantity * product.capacity_units`. Les affectations
chauffeur/vehicule/depot/zone sont conservees ; elles ne sont pas devinees.
Un plan ordinaire expire apres 15 minutes ; une replanification apres 2 minutes.

## Telephone et geolocalisation

Le partage est volontaire et limite a une mission active. Les positions sont
validees, datees, limitees en frequence et supprimees rapidement. Une position
absente ou perimee n'est jamais remplacee par l'adresse de livraison.
La simulation est identifiee separement de la mesure GPS. Un navigateur mobile
peut suspendre l'application en arriere-plan : cette application web n'offre
pas de suivi permanent lorsque l'ecran est verrouille.
La derniere position GPS est remplacee a chaque mesure, sans historique de
trajet. Son expiration est appliquee a la lecture meme avant le passage du
nettoyeur TTL MongoDB. Conservation GPS configurable entre 15 et 900 secondes,
et superieure aux intervalles de publication/polling ; simulation distincte
entre 30 et 3600 secondes. Redemarrer le backend apres modification.
La precision > 200 m suspend les ETA et la replanification ; les mesures
jusqu'a 1000 m peuvent etre affichees avec leur precision indiquee.

Pour un telephone du meme Wi-Fi, utiliser un certificat local dont l'autorite
est approuvee par le telephone et dont les SAN couvrent le nom/IP du PC.
HTTP sur `192.168.x.x` ne suffit generalement pas pour `navigator.geolocation`.
Ne pas accepter simplement un certificat non fiable en esperant debloquer le GPS.
Avec des certificats deja crees, dans PowerShell :

```powershell
# Backend : reste accessible uniquement sur le PC.
& .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

```powershell
# Exemple : remplacer l'adresse et les chemins par ceux du PC/certificat.
# Ajouter aussi cette origine exacte a ROUTEWISE_ALLOWED_ORIGINS dans .env,
# et COOKIE_SECURE=true, puis redemarrer le backend.
$env:ROUTEWISE_TLS_CERT = 'C:\certificats\routewise.pem'
$env:ROUTEWISE_TLS_KEY = 'C:\certificats\routewise-key.pem'
Set-Location frontend
npm run dev -- --host 0.0.0.0
```

Ouvrir `https://ADRESSE_DU_PC:5173` sur le telephone. Autoriser uniquement le
port 5173 sur le profil reseau prive du pare-feu si necessaire. Le proxy Vite
transmet `/api` au backend local ; aucune ouverture CORS globale, de port Mongo
ou de backend sur le reseau n'est necessaire. Mongo conserve son binding
`127.0.0.1:27018`. `Permissions-Policy` autorise maintenant `geolocation=(self)`.
Ne jamais commiter la cle TLS. Pour revenir au mode local HTTP, retirer les
variables TLS et remettre `COOKIE_SECURE=false`. Le serveur Vite sert ici
uniquement a une recette sur reseau prive, sans publication Internet.

## Verification sans toucher aux donnees de demonstration

Les tests unitaires n'utilisent pas Mongo. Les tests d'integration optionnels
creent une base unique `routewise_test_*` et la conservent pour inspection :

```powershell
$env:ROUTEWISE_INTEGRATION = '1'
& .\.venv\Scripts\python.exe -m pytest -v -s tests/test_integration_workflow.py
Remove-Item Env:ROUTEWISE_INTEGRATION
```

Ils lisent les identifiants locaux cote serveur, sans les afficher. Aucun reset,
drop de base ou changement des comptes de demonstration n'est effectue.
Le bilan des controles executes pour cette livraison est dans
[AVANCEMENT](docs/AVANCEMENT.md), avec leurs limites.
