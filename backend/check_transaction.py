from uuid import uuid4

from backend.database import Settings, create_mongo_client


def main():
    settings = Settings()
    marker = f"transaction-check-{uuid4()}"

    with create_mongo_client(settings) as client:
        database = client[settings.mongo_db]

        # Crée la collection avant la transaction si nécessaire.
        database.transaction_checks.update_one(
            {"_id": "setup"},
            {"$setOnInsert": {"purpose": "transaction test"}},
            upsert=True,
        )

        with client.start_session() as session:
            session.start_transaction()

            try:
                database.transaction_checks.insert_one(
                    {"_id": marker},
                    session=session,
                )

                found_inside = database.transaction_checks.find_one(
                    {"_id": marker},
                    session=session,
                )

                if found_inside is None:
                    raise RuntimeError(
                        "Le document est introuvable dans la transaction."
                    )
            finally:
                if session.in_transaction:
                    session.abort_transaction()

        found_after = database.transaction_checks.find_one(
            {"_id": marker}
        )

        if found_after is not None:
            raise RuntimeError(
                "Le document existe encore après annulation."
            )

        print("Transaction exécutée avec le compte applicatif.")
        print("Annulation vérifiée : document temporaire absent.")


if __name__ == "__main__":
    main()