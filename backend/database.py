from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from pymongo import MongoClient


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    mongo_host: str = "127.0.0.1"
    mongo_port: int = 27018
    mongo_db: str
    mongo_app_user: str
    mongo_app_password: SecretStr

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


def create_mongo_client(settings: Settings) -> MongoClient:
    return MongoClient(
        host=settings.mongo_host,
        port=settings.mongo_port,
        username=settings.mongo_app_user,
        password=settings.mongo_app_password.get_secret_value(),
        authSource=settings.mongo_db,
        tz_aware=True,
        replicaSet="rs0",
        directConnection=True,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
        socketTimeoutMS=5000,
    )