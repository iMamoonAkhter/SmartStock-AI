"""Interactively initialize one store/admin using the migrated MySQL database."""

import sys
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path

PYTHON_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PYTHON_ROOT))

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import close_database, get_session_factory
from app.services.bootstrap import (
    BootstrapConflict,
    InitialAdminInput,
    initialize_admin,
)


def main() -> int:
    print("Initialize a store and administrator. Existing records are preserved.")
    try:
        store_code = input("Store code: ")
        store_name = input("Store name: ")
        full_name = input("Admin full name: ")
        email = input("Admin email: ")
        with warnings.catch_warnings():
            # Refuse fallback input that could echo a password to the terminal.
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("Admin password (12-128 characters, upper/lower/number/symbol): ")
            confirmation = getpass("Confirm password: ")
        if password != confirmation:
            print("Passwords did not match. No database changes were made.", file=sys.stderr)
            return 1
        data = InitialAdminInput(
            store_code=store_code, store_name=store_name, full_name=full_name,
            email=email, password=password,
        )
        del password, confirmation
        with get_session_factory()() as session, session.begin():
            result = initialize_admin(session, data)
        print(
            f"Administrator ready (store ID {result.store_id}, user ID {result.user_id}). "
            "Existing passwords, names, and memberships were preserved."
        )
        return 0
    except ValidationError as error:
        fields = sorted({str(item["loc"][0]) for item in error.errors() if item["loc"]})
        print("Invalid input in: " + ", ".join(fields) + ". No changes committed.", file=sys.stderr)
    except BootstrapConflict as error:
        print(str(error) + " No changes committed.", file=sys.stderr)
    except (GetPassWarning, EOFError, KeyboardInterrupt):
        print("Input cancelled or secure password entry unavailable. No changes committed.", file=sys.stderr)
    except (SQLAlchemyError, ValueError, RuntimeError):
        print(
            "Initialization failed. Check database connectivity, migrations, and existing "
            "records. No credentials are printed; no changes committed.", file=sys.stderr,
        )
    finally:
        close_database()
    return 1


if __name__ == "__main__":
    sys.exit(main())
