# RouteWise

RouteWise est une démonstration locale de coordination de dépôts, stocks,
véhicules, chauffeurs et livraisons pour le PFA IA & Data de l’EMSI.

## Pré-requis

- Windows PowerShell
- Python 3.11 avec l’environnement `.venv`
- Node.js/npm
- Docker Desktop avec Compose

Les secrets restent dans `.env` local et ne doivent jamais être copiés dans le
chat, un commit ou le bundle frontend.

## Démarrage local

```powershell
docker compose up -d
& .\.venv\Scripts\python.exe -m backend.seed
& .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Dans une seconde console :

```powershell
Set-Location frontend
npm install
npm run dev -- --host 127.0.0.1
```

Ouvrir `http://127.0.0.1:5173`. Le proxy Vite envoie `/api` vers FastAPI.
Pour arrêter sans supprimer les données : `Ctrl+C`, puis
`docker compose stop`. Ne pas utiliser `docker compose down -v`.

Le responsable initial est créé séparément, à la demande, avec :

```powershell
& .\.venv\Scripts\python.exe -m backend.create_admin
```

## Scénario de démonstration

1. Inscrire un client dans l’interface, se connecter et saisir une commande
   Casablanca avec créneau, zone et coordonnées.
2. Vérifier l’historique client, puis connecter le responsable dans une autre
   session et affecter la commande au dépôt.
3. Créer/provisionner un chauffeur et un véhicule, attribuer la commande,
   charger puis faire partir la mission.
4. Utiliser la carte et proposer une tournée pour des commandes coordonnées.
   La matrice et les durées de cette version sont simulées et versionnées.
5. Signaler une panne, proposer un secours, faire approuver puis confirmer le
   transfert. Le transfert ne déduit pas une seconde fois le stock.
6. Consulter `/docs` localement ou les écrans pour observer les statuts.

## Vérifications

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
& .\.venv\Scripts\python.exe -m compileall -q backend tests
Set-Location frontend
npm run lint
npm run build
npm audit --omit=dev
```

`pip-audit` est exécuté dans l’environnement de développement. Les recettes
mutantes ont utilisé une base MongoDB dédiée séparée de la démonstration.
L’état détaillé et les contrôles non exécutés sont dans
`docs/AVANCEMENT.md`.

## Limites

Les durées de trajet et les résultats IA sont simulés, l’historique n’est pas
une donnée réelle sous licence, et aucune couverture de toutes les villes du
Maroc n’est revendiquée. OSRM réel, apprentissage supervisé, fenêtres horaires
complètes du solveur, position GPS réelle et audit historique Gitleaks restent
à traiter avant toute livraison publique. Aucun déploiement public n’est prévu.
