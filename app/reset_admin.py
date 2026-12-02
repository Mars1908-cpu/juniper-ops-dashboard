"""Regenerates the admin username/password. Run with: python -m app.reset_admin"""
import logging

from . import database, auth

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main():
    database.init_db()
    database.delete_admin_auth()
    auth.ensure_admin_exists()
    print(f"New admin credentials written to {auth.CREDENTIALS_FILE}")


if __name__ == "__main__":
    main()
