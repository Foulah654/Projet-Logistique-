# Donnees RouteWise

`simulated_travel_history.csv` est un jeu entierement simule pour la
demonstration locale. Il ne provient ni d'OSRM ni de GPS reel et ne doit pas
etre presente comme une validation sur toutes les villes du Maroc.

Le generateur local est deterministe et ne depend d'aucune source externe.
Il n'y a donc pas de licence tierce a attribuer. L'historique d'entrainement
est separe des commandes MongoDB de demonstration.

Variables :

- `observed_at` : date d'observation simulee, utilisee pour la separation temporelle ;
- `origin_city`, `destination_city` : villes connues avant le depart ;
- `departure_hour` : heure locale connue avant le depart ;
- `distance_km` : distance de reference connue avant le depart ;
- `duration_minutes` : cible simulee de duree observee.

Les resultats de prediction doivent rester etiquetes `simulated` tant qu'un
historique reel, documente et exploitable sous licence n'est pas fourni.
