"""Ask Open Library for books and save them to a data file. It does not touch a database.

A small trial:  python -m scripts.fetch_books --per-subject 3 --output data/books-trial.json
The full fetch: python -m scripts.fetch_books
"""

import argparse
import json
import math
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from app.models.book import Subject
from app.services.book_import import (
    FICTION_ALLOWED,
    QUOTAS,
    SEARCH_TERMS,
    SHARED,
    Collection,
)

SEARCH_URL = "https://openlibrary.org/search.json"
# The app name only. No email or other personal contact.
USER_AGENT = "SilidAklatan/0.1"
# Only the fields we save.
FIELDS = "key,author_name,cover_i,editions,editions.title,editions.language,editions.cover_i"
RESULTS_PER_REQUEST = 100
# Open Library allows 1 request a second without a contact. We wait a little longer.
SECONDS_BETWEEN_REQUESTS = 1.1
TIMEOUT_SECONDS = 30
DEFAULT_OUTPUT = Path("data/books.json")


class FetchError(Exception):
    """Open Library refused or failed. We stop and do not try again."""


def search(client: httpx.Client, term: str, subject: Subject) -> list[Any]:
    query = f'subject:"{term}" language:eng'
    if subject not in FICTION_ALLOWED:
        query += ' -subject:"fiction"'
    params = {
        "q": query,
        "fields": FIELDS,
        # Show the English edition of each book.
        "lang": "en",
        "limit": RESULTS_PER_REQUEST,
    }
    try:
        response = client.get(SEARCH_URL, params=params)
        response.raise_for_status()
        docs = response.json()["docs"]
    except httpx.HTTPStatusError as error:
        raise FetchError(f"Open Library answered {error.response.status_code}") from None
    except httpx.RequestError as error:
        raise FetchError(f"Could not reach Open Library ({type(error).__name__})") from None
    except (ValueError, KeyError, TypeError):
        raise FetchError("Open Library sent an answer we do not understand") from None
    if not isinstance(docs, list):
        raise FetchError("Open Library sent an answer we do not understand")
    return docs


def collect(
    client: httpx.Client,
    per_subject: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
    report: Callable[[str], None] = print,
) -> Collection:
    """Fill each subject, one request at a time. `per_subject` makes a smaller trial."""
    collection = Collection()
    first = True
    for subject in Subject:
        quota = QUOTAS[subject] if per_subject is None else min(per_subject, QUOTAS[subject])
        terms = SEARCH_TERMS[subject]
        for number, term in enumerate(terms, start=1):
            # How many books the subject should hold after this search word.
            target = math.ceil(quota * number / len(terms)) if subject in SHARED else quota
            if collection.count(subject) >= target:
                continue
            if not first:
                sleep(SECONDS_BETWEEN_REQUESTS)
            first = False
            collection.add(search(client, term, subject), subject, target)
        report(f"{subject.value}: {collection.count(subject)} of {quota}")
    return collection


def save(collection: Collection, output: Path) -> None:
    """Write the whole file or nothing."""
    output.parent.mkdir(parents=True, exist_ok=True)
    unfinished = output.with_name(output.name + ".part")
    records = [book.model_dump(mode="json") for book in collection.books]
    unfinished.write_text(
        json.dumps(records, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    unfinished.replace(output)


def main(arguments: list[str] | None = None, client: httpx.Client | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch books from Open Library into a file.")
    parser.add_argument("--per-subject", type=int, help="keep at most this many for each subject")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--replace", action="store_true", help="overwrite an existing file")
    options = parser.parse_args(arguments)
    if options.per_subject is not None and options.per_subject < 1:
        parser.error("--per-subject must be 1 or more")

    # A checked file may hold hand corrections, so it is not overwritten by mistake.
    if options.output.exists() and not options.replace:
        print(f"{options.output} already exists. Add --replace to overwrite it.", file=sys.stderr)
        return 1

    client = client or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
    try:
        with client:
            collection = collect(client, options.per_subject)
    except FetchError as error:
        print(f"Stopped: {error}. Nothing was saved.", file=sys.stderr)
        return 1

    save(collection, options.output)
    print(f"Saved {len(collection.books)} books to {options.output}")
    for reason, number in sorted(collection.skipped.items()):
        print(f"Skipped, {reason}: {number}")
    if options.per_subject is None and len(collection.books) <= 500:
        print("This is not more than 500 books. Add search terms or quotas before loading.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
