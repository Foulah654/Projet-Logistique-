from pymongo import ASCENDING

from backend.database import Settings, create_mongo_client


def seed_demo_data(database):
    # Les contraintes d’unicité empêchent les doublons.
    for collection in ("depots", "products", "vehicles"):
        database[collection].create_index("code", unique=True)

    database.stocks.create_index(
        [
            ("depot_code", ASCENDING),
            ("product_code", ASCENDING),
        ],
        unique=True,
    )

    depots = [
        {
            "code": "DEP-CASA",
            "name": "Dépôt Casablanca",
            "city": "Casablanca",
            "location": {
                "type": "Point",
                "coordinates": [-7.625, 33.580],
            },
            "active": True,
        },
        {
            "code": "DEP-RABAT",
            "name": "Dépôt Rabat",
            "city": "Rabat",
            "location": {
                "type": "Point",
                "coordinates": [-6.832, 34.020],
            },
            "active": True,
        },
    ]

    products = [
        {
            "code": "PRD-001",
            "name": "Colis de démonstration A",
            "capacity_units": 1,
        },
        {
            "code": "PRD-002",
            "name": "Colis de démonstration B",
            "capacity_units": 1,
        },
    ]

    stocks = [
        {
            "depot_code": "DEP-CASA",
            "product_code": "PRD-001",
            "physical_quantity": 30,
            "reserved_quantity": 0,
        },
        {
            "depot_code": "DEP-CASA",
            "product_code": "PRD-002",
            "physical_quantity": 0,
            "reserved_quantity": 0,
        },
        {
            "depot_code": "DEP-RABAT",
            "product_code": "PRD-001",
            "physical_quantity": 50,
            "reserved_quantity": 0,
        },
        {
            "depot_code": "DEP-RABAT",
            "product_code": "PRD-002",
            "physical_quantity": 40,
            "reserved_quantity": 0,
        },
    ]

    vehicles = [
        {
            "code": "VEH-CASA-01",
            "depot_code": "DEP-CASA",
            "capacity": 100,
            "status": "available",
        },
        {
            "code": "VEH-CASA-02",
            "depot_code": "DEP-CASA",
            "capacity": 100,
            "status": "available",
        },
        {
            "code": "VEH-RABAT-01",
            "depot_code": "DEP-RABAT",
            "capacity": 100,
            "status": "available",
        },
    ]

    for collection, documents in (
        ("depots", depots),
        ("products", products),
        ("vehicles", vehicles),
    ):
        for document in documents:
            database[collection].update_one(
                {"code": document["code"]},
                {"$setOnInsert": document},
                upsert=True,
            )

    for stock in stocks:
        database.stocks.update_one(
            {
                "depot_code": stock["depot_code"],
                "product_code": stock["product_code"],
            },
            {"$setOnInsert": stock},
            upsert=True,
        )


def main():
    settings = Settings()

    with create_mongo_client(settings) as client:
        database = client[settings.mongo_db]
        database.command("ping")

        seed_demo_data(database)

        print("Initialisation terminée.")
        for collection in ("depots", "products", "stocks", "vehicles"):
            count = database[collection].count_documents({})
            print(f"{collection} : {count} documents")


if __name__ == "__main__":
    main()