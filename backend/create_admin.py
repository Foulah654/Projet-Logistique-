from datetime import datetime, timezone
from getpass import getpass

from email_validator import EmailNotValidError, validate_email
from pymongo.errors import DuplicateKeyError

from backend.database import Settings, create_mongo_client
from backend.security import hash_password, verify_password


def main():
    raw_email = input("Email du responsable : ").strip()

    try:
        email = validate_email(
            raw_email,
            check_deliverability=False,
        ).normalized
    except EmailNotValidError:
        print("Adresse email invalide.")
        return

    email_key = email.casefold()

    password = getpass("Mot de passe (15 caractères minimum) : ")
    confirmation = getpass("Confirme le mot de passe : ")

    if not 15 <= len(password) <= 128:
        print("Le mot de passe doit contenir entre 15 et 128 caractères.")
        return

    if password != confirmation:
        print("Les deux mots de passe sont différents.")
        return

    stored_hash = hash_password(password)

    if not stored_hash.startswith("$argon2id$"):
        raise RuntimeError("Le format de hachage attendu est Argon2id.")

    if not verify_password(password, stored_hash):
        raise RuntimeError("La vérification du hachage a échoué.")

    settings = Settings()

    with create_mongo_client(settings) as client:
        database = client[settings.mongo_db]
        database.command("ping")

        database.users.create_index("email_key", unique=True)

        user = {
            "email": email,
            "email_key": email_key,
            "password_hash": stored_hash,
            "role": "responsable",
            "is_active": True,
            "created_at": datetime.now(timezone.utc),
        }

        try:
            database.users.insert_one(user)
        except DuplicateKeyError:
            print("Un compte possède déjà cet email.")
            return

    print("Compte responsable créé.")
    print("Hachage Argon2id vérifié.")


if __name__ == "__main__":
    main()