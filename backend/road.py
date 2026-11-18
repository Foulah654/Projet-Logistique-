"""Bounded OSRM adapter. No public provider is selected implicitly."""
import json
import math
import os
from collections import OrderedDict
from threading import Lock
from time import monotonic
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


class RoutingUnavailable(Exception):
    pass


class RoadService:
    def __init__(self):
        self.base_url = os.getenv("OSRM_BASE_URL", "").rstrip("/")
        self.timeout = min(20, max(1, float(os.getenv("OSRM_TIMEOUT_SECONDS", "5"))))
        self.ttl = max(0, int(os.getenv("OSRM_CACHE_SECONDS", "300")))
        self.fallback = os.getenv("ROUTING_ALLOW_SIMULATION", "true").lower() == "true"
        self.cache = OrderedDict()
        self.lock = Lock()

    def _get(self, service, locations, **params):
        if len(locations) < 2 or any(len(point) != 2 or any(not isinstance(v, (int,float)) or isinstance(v, bool) or not math.isfinite(v) for v in point) or abs(point[0]) > 180 or abs(point[1]) > 90 for point in locations):
            raise RoutingUnavailable("Coordonnees de routage invalides")
        if not self.base_url:
            raise RoutingUnavailable("OSRM non configure")
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise RoutingUnavailable("URL OSRM invalide")
        coordinates = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in locations)
        key = f"{self.base_url}/{service}/v1/driving/{coordinates}?{urlencode(params)}"
        with self.lock:
            cached = self.cache.get(key)
            if cached and monotonic() - cached[0] < self.ttl:
                return cached[1]
        try:
            with urlopen(key, timeout=self.timeout) as response:
                raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise ValueError("Reponse trop volumineuse")
            result = json.loads(raw)
            if not isinstance(result, dict) or result.get("code") != "Ok":
                raise ValueError("Reponse OSRM non Ok")
        except (URLError, TimeoutError, OSError, ValueError) as error:
            raise RoutingUnavailable(f"OSRM indisponible ({type(error).__name__})") from None
        with self.lock:
            self.cache[key] = (monotonic(), result)
            self.cache.move_to_end(key)
            while len(self.cache) > 128:
                self.cache.popitem(last=False)
        return result

    def matrix(self, locations):
        try:
            if len(locations) > 100:
                raise RoutingUnavailable("Limite de 100 points par matrice OSRM")
            result = self._get("table", locations, annotations="distance,duration")
            size = len(locations)
            rows = [result.get("distances"), result.get("durations")]
            if any(not isinstance(matrix, list) or len(matrix) != size or any(not isinstance(row, list) or len(row) != size or any(not isinstance(value, (int,float)) or isinstance(value,bool) or not math.isfinite(value) or value < 0 for value in row) for row in matrix) for matrix in rows):
                raise RoutingUnavailable("Matrice OSRM incomplete ou trajet inaccessible")
            return ([[round(v) for v in row] for row in rows[0]], [[math.ceil(v / 60) for v in row] for row in rows[1]], "osrm", None)
        except RoutingUnavailable as error:
            if not self.fallback:
                raise
            from backend.routing import build_matrix
            distances, durations = build_matrix(locations)
            return distances, durations, "simulation", str(error)

    def route(self, locations):
        try:
            result = self._get("route", locations, overview="full", geometries="geojson", steps="false")
            route = result["routes"][0]
            geometry = route["geometry"]
            if geometry.get("type") != "LineString" or len(geometry.get("coordinates", [])) < 2 or any(len(point) < 2 or any(not isinstance(v,(int,float)) or not math.isfinite(v) for v in point[:2]) or abs(point[0]) > 180 or abs(point[1]) > 90 for point in geometry["coordinates"]):
                raise RoutingUnavailable("Geometrie OSRM invalide")
            if any(not isinstance(route.get(key), (int,float)) or not math.isfinite(route[key]) or route[key] < 0 for key in ("distance", "duration")):
                raise RoutingUnavailable("Duree ou distance OSRM invalide")
            return {"geometry": geometry, "distance_meters": round(route["distance"]), "duration_minutes": math.ceil(route["duration"] / 60), "source": "osrm", "warning": None}
        except (RoutingUnavailable, KeyError, IndexError, TypeError) as error:
            if not self.fallback:
                raise RoutingUnavailable(str(error)) from None
            from backend.routing import build_matrix
            distances, durations = build_matrix(locations)
            return {"geometry": {"type": "LineString", "coordinates": locations}, "distance_meters": sum(distances[i][i+1] for i in range(len(locations)-1)), "duration_minutes": sum(durations[i][i+1] for i in range(len(locations)-1)), "source": "simulation", "warning": str(error)}


road_service = RoadService()
