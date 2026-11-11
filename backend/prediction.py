import csv
import math
from datetime import datetime
from pathlib import Path
from statistics import median

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import require_responsable


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = PROJECT_ROOT / "data" / "simulated_travel_history.csv"
router = APIRouter(prefix="/prediction", tags=["Prédiction des durées"])


class TravelInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    origin_city: str = Field(min_length=2, max_length=100)
    destination_city: str = Field(min_length=2, max_length=100)
    departure_hour: int = Field(ge=0, le=23)
    distance_km: float = Field(gt=0, le=2_000)


def load_history() -> list[dict]:
    with DATASET_PATH.open(newline="", encoding="utf-8") as handle:
        return [
            {
                **row,
                "observed_at": datetime.strptime(row["observed_at"], "%Y-%m-%d"),
                "departure_hour": int(row["departure_hour"]),
                "distance_km": float(row["distance_km"]),
                "duration_minutes": float(row["duration_minutes"]),
            }
            for row in csv.DictReader(handle)
        ]


def percentile(values: list[float], level: float) -> float:
    if not values:
        raise ValueError("empty values")
    ordered = sorted(values)
    position = (len(ordered) - 1) * level
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def estimate_duration(payload: TravelInput, history: list[dict] | None = None) -> dict:
    records = history if history is not None else load_history()
    key = (payload.origin_city.casefold(), payload.destination_city.casefold())
    route_records = [
        row
        for row in records
        if (row["origin_city"].casefold(), row["destination_city"].casefold()) == key
    ]
    source = "simulated_history_route"
    if not route_records:
        values = [row["duration_minutes"] for row in records]
        source = "simulated_history_global_fallback"
    else:
        values = [row["duration_minutes"] for row in route_records]

    if not values:
        median_minutes = max(5.0, payload.distance_km / 35 * 60)
        high_minutes = median_minutes * 1.35
        source = "geodesic_fallback_no_model"
    else:
        median_minutes = float(median(values))
        high_minutes = float(percentile(values, 0.9))

    return {
        "median_minutes": round(median_minutes, 2),
        "p90_minutes": round(high_minutes, 2),
        "source": source,
        "simulated": True,
        "dataset": DATASET_PATH.name,
    }


def evaluate_history() -> dict:
    records = sorted(load_history(), key=lambda row: row["observed_at"])
    train_end = max(1, int(len(records) * 0.6))
    validation_end = max(train_end + 1, int(len(records) * 0.8))
    train = records[:train_end]
    test = records[validation_end:]
    train_values = [row["duration_minutes"] for row in train]
    median_prediction = float(median(train_values))
    p90_prediction = float(percentile(train_values, 0.9))
    errors = [abs(row["duration_minutes"] - median_prediction) for row in test]
    quantile_loss = sum(
        (0.9 * (actual - p90_prediction) if actual >= p90_prediction else 0.1 * (p90_prediction - actual))
        for actual in [row["duration_minutes"] for row in test]
    ) / len(test)
    coverage = sum(row["duration_minutes"] <= p90_prediction for row in test) / len(test)
    return {
        "dataset": DATASET_PATH.name,
        "provenance": "simulation locale déterministe",
        "simulated": True,
        "chronological_split": {"train": len(train), "validation": validation_end - train_end, "test": len(test)},
        "metrics": {
            "mae_minutes": round(sum(errors) / len(errors), 2),
            "p90_pinball_loss_minutes": round(quantile_loss, 2),
            "p90_coverage": round(coverage, 3),
        },
        "fallback": "distance / 35 km/h puis marge 35% si l’historique est absent",
    }


@router.post("/estimate")
def estimate(payload: TravelInput):
    try:
        return estimate_duration(payload)
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Modèle de durée indisponible") from error


@router.get("/evaluation", dependencies=[Depends(require_responsable)])
def evaluation(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        return evaluate_history()
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Évaluation indisponible") from error
