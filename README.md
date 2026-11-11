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

1. Dans l'interface, inscrire un client, se connecter et creer une commande
   Casablanca avec zone, coordonnees et creneau futur.
2. Dans une session responsable, affecter la commande au depot, provisionner
   un chauffeur et un vehicule, puis attribuer la commande.
3. Utiliser `POST /routes/plan` avec `vehicle_codes` pour proposer une tournee
   multi-vehicules. Chaque vehicule respecte son depot, sa zone, sa capacite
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

Les matrices, durees et observations IA sont simulees et ne proviennent pas
d'OSRM ou de GPS reel. Les metriques ne representent pas toutes les villes du
Maroc. La limitation API est locale au processus. Le solveur multi-vehicules
reste une affectation heuristique avant OR-Tools, avec une matrice locale ; une
optimisation globale multi-depots plus riche reste possible.
