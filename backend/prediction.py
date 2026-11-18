import csv
import math
from functools import lru_cache
from datetime import datetime
from pathlib import Path
from statistics import median

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sklearn.ensemble import GradientBoostingRegressor

from backend.auth import require_responsable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = PROJECT_ROOT / "data" / "simulated_travel_history.csv"
router = APIRouter(prefix="/prediction", tags=["Prediction des durees"])


class TravelInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    origin_city: str = Field(min_length=2, max_length=100)
    destination_city: str = Field(min_length=2, max_length=100)
    departure_hour: int = Field(ge=0, le=23)
    distance_km: float = Field(gt=0, le=2_000)


def load_history() -> list[dict]:
    with DATASET_PATH.open(newline="", encoding="utf-8") as handle:
        return [{
            **row,
            "observed_at": datetime.strptime(row["observed_at"], "%Y-%m-%d"),
            "departure_hour": int(row["departure_hour"]),
            "distance_km": float(row["distance_km"]),
            "duration_minutes": float(row["duration_minutes"]),
        } for row in csv.DictReader(handle)]


def percentile(values: list[float], level: float) -> float:
    if not values:
        raise ValueError("empty values")
    ordered = sorted(values)
    position = (len(ordered) - 1) * level
    lower, upper = math.floor(position), math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _route_code(origin: str, destination: str) -> int:
    text = f"{origin.casefold()}->{destination.casefold()}"
    return sum((index + 1) * ord(char) for index, char in enumerate(text)) % 10000


def _features(records: list[dict]) -> list[list[float]]:
    return [[
        row["distance_km"],
        row["departure_hour"],
        int(7 <= row["departure_hour"] <= 9 or 16 <= row["departure_hour"] <= 19),
        _route_code(row["origin_city"], row["destination_city"]),
    ] for row in records]


def _fit_models(records: list[dict]):
    kwargs = {"random_state": 42, "n_estimators": 60}
    model = GradientBoostingRegressor(loss="squared_error", **kwargs)
    p90_model = GradientBoostingRegressor(loss="quantile", alpha=0.9, **kwargs)
    features = _features(records)
    target = [row["duration_minutes"] for row in records]
    model.fit(features, target)
    p90_model.fit(features, target)
    return model, p90_model


def _train_models(records: list[dict], calibration_records: list[dict] | None = None, calibration_training_records: list[dict] | None = None):
    model, p90_model = _fit_models(records)
    correction = 0.0
    if calibration_records and calibration_training_records:
        _, calibration_p90_model = _fit_models(calibration_training_records)
        validation_actual = [row["duration_minutes"] for row in calibration_records]
        validation_p90 = calibration_p90_model.predict(_features(calibration_records)).tolist()
        residuals = [actual - predicted for actual, predicted in zip(validation_actual, validation_p90)]
        # Split-conformal style correction. With only 12 validation rows, the
        # finite-sample 90 percent quantile is unstable; using the maximum
        # residual guarantees the observed validation coverage instead of
        # pretending that a smooth P90 is well calibrated.
        correction = max(0.0, max(residuals))
    return model, p90_model, correction


def _split(records: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    ordered = sorted(records, key=lambda row: row["observed_at"])
    train_end = max(1, int(len(ordered) * 0.6))
    validation_end = max(train_end + 1, int(len(ordered) * 0.8))
    return ordered[:train_end], ordered[train_end:validation_end], ordered[validation_end:]


def _pinball(actual: list[float], predicted: list[float], quantile: float) -> float:
    return sum(quantile * (value - estimate) if value >= estimate else (1 - quantile) * (estimate - value) for value, estimate in zip(actual, predicted)) / len(actual)


def _strategy_metrics(actual, median_values, p90_values, distances) -> dict:
    underestimation = [max(value - estimate, 0) for value, estimate in zip(actual, median_values)]
    return {
        "mae_minutes": round(sum(abs(value - estimate) for value, estimate in zip(actual, median_values)) / len(actual), 2),
        "underestimation_minutes_total": round(sum(underestimation), 2),
        "p90_empirical_coverage": round(sum(value <= estimate for value, estimate in zip(actual, p90_values)) / len(actual), 3),
        "distance_km_total": round(sum(distances), 2),
    }


@lru_cache(maxsize=4)
def _cached_models(mtime):
    train, validation, _ = _split(load_history())
    return _train_models(train, validation, train)


def estimate_duration(payload: TravelInput, history: list[dict] | None = None) -> dict:
    records = history if history is not None else load_history()
    train, validation, _ = _split(records)
    source = "simulated_trained_gradient_boosting"
    if len(train) >= 4:
        model, p90_model, correction = _cached_models(DATASET_PATH.stat().st_mtime_ns) if history is None else _train_models(train, validation, train)
        features = [[payload.distance_km, payload.departure_hour, int(7 <= payload.departure_hour <= 9 or 16 <= payload.departure_hour <= 19), _route_code(payload.origin_city, payload.destination_city)]]
        median_minutes = float(model.predict(features)[0])
        high_minutes = float(p90_model.predict(features)[0]) + correction
        model_name = "GradientBoostingRegressor"
    else:
        values = [row["duration_minutes"] for row in train]
        median_minutes = float(median(values)) if values else max(5.0, payload.distance_km / 35 * 60)
        high_minutes = float(percentile(values, 0.9)) if values else median_minutes * 1.35
        source = "simulated_median_fallback"
        model_name = "median_fallback"
    return {
        "median_minutes": round(max(1.0, median_minutes), 2),
        "p90_minutes": round(max(median_minutes, high_minutes), 2),
        "source": source,
        "simulated": True,
        "dataset": DATASET_PATH.name,
        "model": model_name,
    }


def evaluate_history() -> dict:
    records = load_history()
    train, validation, test = _split(records)
    actual = [row["duration_minutes"] for row in test]
    distances = [row["distance_km"] for row in test]
    baseline_values = [row["duration_minutes"] for row in train]
    baseline_median = median(baseline_values)
    baseline_p90 = percentile(baseline_values, 0.9)
    baseline = _strategy_metrics(actual, [baseline_median] * len(test), [baseline_p90] * len(test), distances)
    baseline["p90_pinball_loss_minutes"] = round(_pinball(actual, [baseline_p90] * len(test), 0.9), 2)
    model, p90_model, correction = _train_models(train, validation, train)
    predicted = model.predict(_features(test)).tolist()
    predicted_p90 = [value + correction for value in p90_model.predict(_features(test)).tolist()]
    trained = _strategy_metrics(actual, predicted, predicted_p90, distances)
    trained["p90_pinball_loss_minutes"] = round(_pinball(actual, predicted_p90, 0.9), 2)
    _, validation_p90_model = _fit_models(train)
    validation_raw = validation_p90_model.predict(_features(validation)).tolist()
    validation_coverage = sum(
        row["duration_minutes"] <= raw + correction
        for row, raw in zip(validation, validation_raw)
    ) / len(validation)
    return {
        "dataset": DATASET_PATH.name,
        "provenance": "simulation locale deterministe; aucune donnee client ou OSRM",
        "license": "Donnees synthetiques generees pour RouteWise, sans source externe",
        "simulated": True,
        "chronological_split": {"train": len(train), "validation": len(validation), "test": len(test)},
        "strategies": {"baseline_median": baseline, "trained_gradient_boosting": trained},
        "metrics": {
            "mae_minutes": trained["mae_minutes"],
            "p90_pinball_loss_minutes": trained["p90_pinball_loss_minutes"],
            "p90_empirical_coverage": trained["p90_empirical_coverage"],
        },
        "comparison": {
            "underestimation_minutes_delta_trained_minus_baseline": round(trained["underestimation_minutes_total"] - baseline["underestimation_minutes_total"], 2),
            "distance_km_delta_trained_minus_baseline": round(trained["distance_km_total"] - baseline["distance_km_total"], 2),
        },
        "p90_calibration": {
            "method": "maximum validation residual, clipped at zero",
            "correction_minutes": round(correction, 2),
            "validation_coverage": round(validation_coverage, 3),
            "test_not_used_for_calibration": True,
        },
        "features_available_before_prediction": ["origin_city", "destination_city", "departure_hour", "distance_km"],
        "fallback": "median historique puis distance / 35 km/h avec marge si le modele est indisponible",
    }


def evaluate_routing_strategies() -> dict:
    """Execute identical synthetic plans with identical realized durations."""
    from backend.routing import SERVICE_MINUTES, build_matrix, solve_order

    records = load_history()
    train, validation, test = _split(records)
    values = [row["duration_minutes"] for row in train]
    baseline_median = median(values)
    baseline_p90 = percentile(values, 0.9)
    model, p90_model, correction = _train_models(train, validation, train)
    model_medians = model.predict(_features(test)).tolist()
    model_p90 = [value + correction for value in p90_model.predict(_features(test)).tolist()]
    city_coordinates = {
        "Casablanca": (-7.5898, 33.5731),
        "Rabat": (-6.8498, 34.0209),
        "Kenitra": (-6.5802, 34.261),
        "El Jadida": (-8.501, 33.2316),
        "Marrakech": (-8.008, 31.63),
    }
    window_start = 60
    window_end = 300

    def run_policy(medians, p90_values):
        executions = []
        geometry_distance_km = 0.0
        geometry_one_way_km = 0.0
        unserved = []
        for index, record in enumerate(test):
            locations = [city_coordinates[record["origin_city"]], city_coordinates[record["destination_city"]]]
            distances, matrix_durations = build_matrix(locations)
            matrix_durations[0][1] = round(medians[index])
            matrix_durations[1][0] = round(medians[index])
            try:
                sequence, arrivals = solve_order(
                    [str(index)],
                    distances,
                    matrix_durations,
                    [(0, window_end + SERVICE_MINUTES), (window_start, window_end)],
                )
            except HTTPException:
                unserved.append({"index": index, "reason": "predicted_duration_outside_window"})
                continue
            if not sequence:
                continue
            geometry_distance_km += 2 * distances[0][1] / 1000
            geometry_one_way_km += distances[0][1] / 1000
            planned_arrival = arrivals[0]
            actual_arrival = max(record["duration_minutes"], window_start)
            service_completion = actual_arrival + SERVICE_MINUTES
            executions.append({
                "origin_city": record["origin_city"],
                "destination_city": record["destination_city"],
                "historical_distance_km": record["distance_km"],
                "geometry_distance_km": round(2 * distances[0][1] / 1000, 2),
                "planned_arrival_minutes": planned_arrival,
                "departure_minutes": 0,
                "waiting_minutes": max(window_start - round(medians[index]), 0),
                "realized_travel_minutes": record["duration_minutes"],
                "actual_arrival_minutes": round(actual_arrival, 2),
                "service_minutes": SERVICE_MINUTES,
                "service_completion_minutes": round(service_completion, 2),
                "window_end_minutes": window_end,
                "true_delay_minutes": round(max(service_completion - window_end, 0), 2),
                "p90_minutes": round(p90_values[index], 2),
            })
        return {
            "p90_empirical_coverage": round(sum(actual <= high for actual, high in zip([row["duration_minutes"] for row in test], p90_values)) / len(test), 3),
            "true_delay_minutes_total": round(sum(item["true_delay_minutes"] for item in executions), 2),
            "orders_on_time": sum(item["true_delay_minutes"] == 0 for item in executions),
            "on_time_served_rate": round(sum(item["true_delay_minutes"] == 0 for item in executions) / len(executions), 3),
            "on_time_global_rate": round(sum(item["true_delay_minutes"] == 0 for item in executions) / len(test), 3),
            "waiting_minutes_total": round(sum(item["waiting_minutes"] for item in executions), 2),
            "distance_km_total": round(geometry_distance_km, 2),
            "one_way_geometry_distance_km_total": round(geometry_one_way_km, 2),
            "vehicles_used": len(executions),
            "orders_served": len(executions),
            "orders_unserved": len(unserved),
            "unserved_reasons": unserved,
            "execution_sample": executions[:3],
        }

    return {
        "simulated": True,
        "definition": {
            "p90_empirical_coverage": "proportion of realized travel durations <= predicted P90",
            "true_delay_minutes_total": "sum(max(service completion - window end, 0))",
            "on_time_served_rate": "proportion of served orders with zero true delay",
            "on_time_global_rate": "proportion of all test orders with zero true delay; unserved orders are not on time",
            "waiting_minutes_total": "sum(wait until the synthetic window opens)",
            "distance_km_total": "origin-to-destination-and-return geodesic distance from city coordinates",
            "orders_unserved": "orders not included in a feasible route",
        },
        "execution_assumption": "Each historical test trip is an independent one-stop plan; no unobserved inter-stop duration is invented.",
        "historical_distance_km_total": round(sum(row["distance_km"] for row in test), 2),
        "historical_distance_definition": "synthetic one-way road-like feature distance",
        "route_distance_definition": "geodesic outbound plus return to the origin depot",
        "same_orders": len(test),
        "same_resources": {"vehicles": len(test), "capacity": 1, "matrix": "demo-haversine-v1"},
        "strategies": {
            "baseline_median": run_policy([baseline_median] * len(test), [baseline_p90] * len(test)),
            "trained_calibrated_gradient_boosting": run_policy(model_medians, model_p90),
        },
        "chronological_split": {"train": len(train), "validation": len(validation), "test": len(test)},
        "multi_stop_demo": _multi_stop_demo(),
    }


def _multi_stop_demo() -> dict:
    """Reproducible local multi-stop feasibility scenario, not observed data."""
    from backend.routing import SERVICE_MINUTES, build_matrix, solve_order

    locations = [
        (-7.625, 33.580),
        (-7.620, 33.582),
        (-7.615, 33.590),
        (-7.618, 33.598),
        (-7.608, 33.588),
    ]
    distances, durations = build_matrix(locations)
    windows = [(0, 600), (0, 240), (20, 300), (40, 360), (60, 420)]
    sequence, completions = solve_order([f"local-{index}" for index in range(4)], distances, durations, windows)
    nodes = [0] + [index + 1 for index in sequence] + [0]
    route_distance = sum(distances[first][second] for first, second in zip(nodes, nodes[1:])) / 1000
    return {
        "simulated": True,
        "scenario": "deterministic local multi-stop feasibility and optimization",
        "orders": 4,
        "vehicles_used": 1,
        "sequence": sequence,
        "service_completion_minutes": [completions[index] for index in sequence],
        "time_window_reference": "service_completion",
        "service_minutes": SERVICE_MINUTES,
        "distance_km": round(route_distance, 3),
        "distance_units": "km geodesic matrix, depot return included",
        "matrix": "demo-haversine-v1",
        "realized_durations": "not observed; feasibility illustration only",
    }


@router.post("/estimate")
def estimate(payload: TravelInput):
    try:
        return estimate_duration(payload)
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Modele de duree indisponible") from error


@router.get("/evaluation", dependencies=[Depends(require_responsable)])
def evaluation(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        return evaluate_history()
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Evaluation indisponible") from error


@router.get("/routing-evaluation", dependencies=[Depends(require_responsable)])
def routing_evaluation(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        return evaluate_routing_strategies()
    except (OSError, ValueError, HTTPException) as error:
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(status_code=503, detail="Evaluation de planification indisponible") from error
