# Recette RouteWise : trois acteurs et continuite de livraison

Executer cette recette sur une base de test distincte. Ne pas modifier les statuts
dans Mongo pour debloquer une etape. Les tests API font les transitions via les
endpoints et conservent leur base comme preuve.

## Preparer une base et les interfaces

Depuis la racine du projet, PowerShell :

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:ROUTEWISE_INTEGRATION = '1'
& .\.venv\Scripts\python.exe -m pytest -v -s tests/test_integration_workflow.py
Remove-Item Env:ROUTEWISE_INTEGRATION
# Copier la valeur RETAINED_DATABASE affichee ci-dessus.
& .\.venv\Scripts\python.exe scripts/serve_test_workspace.py --database NOM_ROUTEWISE_TEST_AFFICHE
```

Le serveur de recette ecoute uniquement `127.0.0.1:8001`, refuse les noms hors
`routewise_test_*`, et ne lance pas le lifespan de la base de demonstration.
Dans une seconde console :

```powershell
$env:ROUTEWISE_API_TARGET = 'http://127.0.0.1:8001'
Set-Location frontend
npm run dev -- --host 127.0.0.1 --port 5174
```

Ouvrir `http://127.0.0.1:5174`. Trois comptes **jetables de test uniquement**
sont crees par le serveur de recette :

| Role | Email |
|---|---|
| Responsable | browser-responsable@integration.example.com |
| Client | browser-client@integration.example.com |
| Chauffeur | browser-chauffeur@integration.example.com |

Mot de passe de ces fixtures : `RouteWise-Browser-Test-2026!`.
Les comptes precedents des tests sont conserves. L'interface permet aussi de
creer deux chauffeurs jetables supplementaires avec des adresses uniques.
Ne pas reutiliser ces identifiants sur une base contenant de vraies donnees.

## Commande, trajet et partage

1. Client : creer deux commandes PRD-001 de quantite 1, avec coordonnees proches
   du depot (ex. Casablanca : 33.585/-7.615 et 33.590/-7.610), et un creneau
   debutant dans 30 minutes et finissant dans 8 heures. Le creneau concerne la
   **fin du service**, et non l'arrivee. Adapter villes et coordonnees au depot
   reellement configure. La date est toujours future, jamais une date figee.
2. Responsable : reserver le stock via « Affecter ». Ajouter un chauffeur et
   l'associer a un vehicule du meme depot. Prevoir un second vehicule et un
   second chauffeur libres pour le secours, compatibles avec tout le chargement.
   Si les vehicules de la base de preuve sont occupes par d'autres tests,
   creer des ressources jetables via l'API `/fleet/vehicles` et l'interface
   d'ajout chauffeur ; ne pas les liberer artificiellement dans Mongo.
3. Affecter les deux commandes au chauffeur, choisir le vehicule en planification,
   verifier les motifs detailles des commandes exclues, calculer puis publier.
   Le resultat doit afficher la distance, la duree calculee selon la politique
   choisie et la provenance. Avec OSRM configure, le trait suit les routes.
   Sans fournisseur, la carte et les donnees portent explicitement « simulation ».
   Le depot, les arrets numerotes et le retour sont visibles. Repeter publication
   ne double rien.
4. Chauffeur : charger puis demarrer chaque mission. Verifier l'ordre du plan
   et la carte. Cliquer « Activer ma localisation » pour donner son consentement.
   Autoriser/refuser le navigateur : precision, heure, erreurs et arret du
   partage doivent etre lisibles. Pour le telephone, suivre la procedure HTTPS
   du [README](../README.md#telephone-et-geolocalisation).
5. Responsable : verifier position recente et progression. Chauffeur : verifier
   sa position et le trace de sa tournee. Client : verifier la destination et la
   position partagee sur la carte, sans autres arrets ni geometrie de la tournee.
   Sans mesure, aucune fausse position GPS n'est affichee. Arreter le partage et
   verifier la disparition/expiration de la position.

## Simulation, retard et replanification

6. Pour une demonstration sans GPS, le responsable active « Scenario simule »
   et donne un identifiant, par exemple `recette-pfa`. Placer un point pour une
   mission active : la collection et la provenance sont distinctes du GPS.
   Deplacer manuellement le point pour simuler le deplacement du vehicule.
   Ce mode ne prouve pas une acquisition GPS physique.
7. Pour produire un retard tout en restant dans le creneau, eloigner le point
   (ex. vers Rabat depuis Casablanca), ou attendre une derive du planning.
   L'ETA propage voyage, attente et service des arrets restants. Une derive
   significative du planning ou du creneau affiche une recommandation de
   replanification. Les durees gardent leur source : OSRM ou simulation, jamais
   trafic en direct. L'IA est issue de donnees synthetiques.
8. Dans « Adapter une tournee active », choisir explicitement Simulation et
   le meme scenario (ou GPS pour une mesure physique). Rafraichir le point
   juste avant le calcul : la replanification exige une position de moins de
   120 secondes, avec precision <= 200 m. Examiner ancien/nouvel ordre et
   geometrie. Approuver sous 2 minutes. Les livraisons terminees restent intactes,
   aucun colis embarque n'est remis en stock. Si un creneau est devenu impossible,
   le refus est attendu ; ne pas changer les statuts pour le contourner.

## Panne, recuperation et livraison

9. Chauffeur : declarer la panne. Choisir la source GPS ou le scenario simule
   utilise pour la position de panne. Une adresse de destination ne sert jamais
   de position de panne par defaut. Sans position exploitable, le secours est
   bloque avec un motif precis.
10. Responsable : rechercher le secours. Examiner le couple vehicule/chauffeur,
    la capacite totale, le trajet de recuperation, sa source et les 20 minutes
    estimees de transfert physique. Approuver ; confirmer le transfert seulement
    apres deplacement et remise physique de tous les colis. Repeter cette action
    doit retourner le meme resultat sans mouvement de stock supplementaire.
11. Chauffeur de secours : se connecter, retrouver tous les colis restants,
    activer son propre partage si souhaite, puis confirmer les livraisons.
    Verifier le statut final chez le client et les notifications internes.
    Aucun email/SMS ou envoi externe n'est configure.

Les tests API automatisent notamment les courses de reservation/publication,
replanification et transfert. Le [bilan](AVANCEMENT.md) distingue leur execution
de la recette navigateur et des controles physiques qui restent manuels.
