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


def _train_models(records: list[dict]):
    kwargs = {"random_state": 42, "n_estimators": 60}
    model = GradientBoostingRegressor(loss="squared_error", **kwargs)
    p90_model = GradientBoostingRegressor(loss="quantile", alpha=0.9, **kwargs)
    features = _features(records)
    target = [row["duration_minutes"] for row in records]
    model.fit(features, target)
    p90_model.fit(features, target)
    return model, p90_model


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
        model, p90_model = _train_models(fit_records)
        features = [[payload.distance_km, payload.departure_hour, int(7 <= payload.departure_hour <= 9 or 16 <= payload.departure_hour <= 19), _route_code(payload.origin_city, payload.destination_city)]]
        median_minutes = float(model.predict(features)[0])
        high_minutes = float(p90_model.predict(features)[0])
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
    model, p90_model = _train_models(fit_records)
    predicted = model.predict(_features(test)).tolist()
    predicted_p90 = p90_model.predict(_features(test)).tolist()
    trained = _strategy_metrics(actual, predicted, predicted_p90, distances)
    trained["p90_pinball_loss_minutes"] = round(_pinball(actual, predicted_p90, 0.9), 2)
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
        "features_available_before_prediction": ["origin_city", "destination_city", "departure_hour", "distance_km"],
        "fallback": "median historique puis distance / 35 km/h avec marge si le modele est indisponible",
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
