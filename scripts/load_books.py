"""Add the books in a data file to the database. It never calls Open Library.

The trial file:  python -m scripts.load_books --file data/books-trial.json
The full file:   python -m scripts.load_books

The database is the one in DATABASE_URL. A database that is not on this
computer is refused unless --allow-remote is added.
"""

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import engine as app_engine
from app.schemas.book import ImportedBook
from app.services import books

DEFAULT_FILE = Path("data/books.json")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# PostgreSQL's code for a table that does not exist.
NO_SUCH_TABLE = "42P01"


class DataFileError(Exception):
    """The file cannot be used. Nothing is loaded from it."""


def read_file(path: Path) -> list[ImportedBook]:
    """Every record is checked before anything is saved."""
    try:
        # utf-8-sig also accepts a file that an editor saved with a byte order mark.
        records = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise DataFileError(f"Could not read {path}") from None
    except ValueError as error:
        raise DataFileError(f"{path} is not a valid JSON file: {error}") from None
    if not isinstance(records, list):
        raise DataFileError(f"{path} must hold a list of books")

    found = []
    for number, record in enumerate(records, start=1):
        try:
            found.append(ImportedBook.model_validate(record))
        except ValidationError as error:
            problem = error.errors()[0]
            field = ".".join(str(part) for part in problem["loc"]) or "record"
            raise DataFileError(f"Book number {number}, {field}: {problem['msg']}") from None
    return found


def main(arguments: list[str] | None = None, engine: Engine = app_engine) -> int:
    parser = argparse.ArgumentParser(description="Load books from a data file.")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument(
        "--allow-remote", action="store_true", help="load into a database that is not local"
    )
    options = parser.parse_args(arguments)

    # The address and password are never printed.
    local = engine.url.host in LOCAL_HOSTS
    if not local and not options.allow_remote:
        print(
            "DATABASE_URL is not a database on this computer. Nothing was loaded.\n"
            "Add --allow-remote only after the data file is checked and the load is approved.",
            file=sys.stderr,
        )
        return 1

    try:
        records = read_file(options.file)
    except DataFileError as error:
        print(f"{error}. Nothing was loaded.", file=sys.stderr)
        return 1

    print(f"Loading {len(records)} books into the {'local' if local else 'REMOTE'} database.")
    try:
        with Session(engine) as db:
            added = books.add_imported(db, records)
    except SQLAlchemyError as error:
        code = getattr(getattr(error, "orig", None), "sqlstate", None)
        if code == NO_SUCH_TABLE:
            reason = "the books table is missing. Run: alembic upgrade head"
        else:
            reason = f"the database failed ({type(error).__name__})"
        print(f"Stopped: {reason}. Nothing was loaded.", file=sys.stderr)
        return 1

    print(f"Added {added}. Skipped {len(records) - added} already saved.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
