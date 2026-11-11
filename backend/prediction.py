import csv
import math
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
    late = [max(value - estimate, 0) for value, estimate in zip(actual, median_values)]
    return {
        "mae_minutes": round(sum(abs(value - estimate) for value, estimate in zip(actual, median_values)) / len(actual), 2),
        "late_minutes_total": round(sum(late), 2),
        "on_time_rate": round(sum(value <= estimate for value, estimate in zip(actual, p90_values)) / len(actual), 3),
        "distance_km_total": round(sum(distances), 2),
        "p90_coverage": round(sum(value <= estimate for value, estimate in zip(actual, p90_values)) / len(actual), 3),
    }


def estimate_duration(payload: TravelInput, history: list[dict] | None = None) -> dict:
    records = history if history is not None else load_history()
    train, validation, _ = _split(records)
    fit_records = train + validation
    source = "simulated_trained_gradient_boosting"
    if len(fit_records) >= 4:
        model, p90_model, correction = _train_models(fit_records, validation, train)
        features = [[payload.distance_km, payload.departure_hour, int(7 <= payload.departure_hour <= 9 or 16 <= payload.departure_hour <= 19), _route_code(payload.origin_city, payload.destination_city)]]
        median_minutes = float(model.predict(features)[0])
        high_minutes = float(p90_model.predict(features)[0]) + correction
        model_name = "GradientBoostingRegressor"
    else:
        values = [row["duration_minutes"] for row in fit_records]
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
    fit_records = train + validation
    actual = [row["duration_minutes"] for row in test]
    distances = [row["distance_km"] for row in test]
    baseline_values = [row["duration_minutes"] for row in fit_records]
    baseline_median = median(baseline_values)
    baseline_p90 = percentile(baseline_values, 0.9)
    baseline = _strategy_metrics(actual, [baseline_median] * len(test), [baseline_p90] * len(test), distances)
    baseline["p90_pinball_loss_minutes"] = round(_pinball(actual, [baseline_p90] * len(test), 0.9), 2)
    model, p90_model, correction = _train_models(fit_records, validation, train)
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
            "p90_coverage": trained["p90_coverage"],
        },
        "comparison": {
            "late_minutes_delta_trained_minus_baseline": round(trained["late_minutes_total"] - baseline["late_minutes_total"], 2),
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
    """Compare prediction policies inside the same OR-Tools route solver.

    The orders, coordinates, vehicle capacity and time windows are identical
    for both policies. Only the predicted travel durations differ. The data
    and coordinates remain synthetic and are not a production benchmark.
    """
    from backend.routing import build_matrix, solve_order

    records = load_history()
    train, validation, test = _split(records)
    fit_records = train + validation
    values = [row["duration_minutes"] for row in fit_records]
    baseline_median = median(values)
    baseline_p90 = percentile(values, 0.9)
    model, p90_model, correction = _train_models(fit_records, validation, train)
    model_medians = model.predict(_features(test)).tolist()
    model_p90 = [value + correction for value in p90_model.predict(_features(test)).tolist()]
    coordinates = [(-7.625, 33.580)] + [(-7.625 + index * 0.002, 33.580 + index * 0.001) for index in range(1, len(test) + 1)]
    distances, base_durations = build_matrix(coordinates)

    def run_policy(medians, p90_values):
        durations = [row[:] for row in base_durations]
        for index, predicted in enumerate(medians, start=1):
            durations[0][index] = round(predicted)
            durations[index][0] = round(predicted)
        sequence, _ = solve_order([str(index) for index in range(len(test))], distances, durations, [(0, 10000)] * (len(test) + 1))
        ordered_actual = [test[index]["duration_minutes"] for index in sequence]
        ordered_medians = [medians[index] for index in sequence]
        ordered_p90 = [p90_values[index] for index in sequence]
        distance_meters = sum(distances[a][b] for a, b in zip([0] + [index + 1 for index in sequence], [index + 1 for index in sequence] + [0]))
        return {
            "on_time_rate": round(sum(actual <= high for actual, high in zip(ordered_actual, ordered_p90)) / len(test), 3),
            "late_minutes_total": round(sum(max(actual - estimate, 0) for actual, estimate in zip(ordered_actual, ordered_medians)), 2),
            "distance_km_total": round(distance_meters / 1000, 2),
            "vehicles_used": 1,
            "orders_served": len(sequence),
            "orders_unserved": len(test) - len(sequence),
        }

    return {
        "simulated": True,
        "definition": {
            "on_time_rate": "actual duration <= predicted P90",
            "late_minutes_total": "sum(max(actual duration - predicted median, 0))",
            "distance_km_total": "same geodesic matrix and returned depot route",
            "orders_unserved": "orders not included in a feasible route",
        },
        "same_orders": len(test),
        "same_resources": {"vehicles": 1, "capacity": len(test), "matrix": "demo-haversine-v1"},
        "strategies": {
            "baseline_median": run_policy([baseline_median] * len(test), [baseline_p90] * len(test)),
            "trained_calibrated_gradient_boosting": run_policy(model_medians, model_p90),
        },
        "chronological_split": {"train": len(train), "validation": len(validation), "test": len(test)},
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
