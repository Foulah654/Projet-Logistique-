# Données RouteWise

Le fichier `simulated_travel_history.csv` est un jeu entièrement simulé pour
la démonstration locale. Il ne provient ni d’OSRM ni de GPS réel, n’est pas
destiné à une décision opérationnelle et ne permet pas d’extrapoler les
résultats à toutes les villes du Maroc.

Variables :

- `observed_at` : date simulée de l’observation, utilisée uniquement pour la
  séparation chronologique ;
- `origin_city`, `destination_city` : villes de départ et d’arrivée ;
- `departure_hour` : heure locale simulée connue avant le départ ;
- `distance_km` : distance de référence simulée ;
- `duration_minutes` : durée observée simulée servant de cible.

Provenance : génération locale déterministe pour RouteWise, sans source externe
et sans licence tierce à attribuer. Les commandes MongoDB de démonstration sont
séparées de cet historique d’entraînement.
