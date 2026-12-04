"""Rules for turning Open Library results into our books. Nothing here uses the network."""

import re
from collections import Counter
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from app.models.book import Subject
from app.schemas.book import ImportedBook, clean_text

# How many books to keep for each subject. Confirmed in
# docs/plans/05-open-library-import.md. The total is 570.
QUOTAS: dict[Subject, int] = {
    Subject.COMPUTING: 90,
    Subject.EDUCATION: 50,
    Subject.ENGLISH: 40,
    Subject.MATHEMATICS: 40,
    Subject.GENERAL_SCIENCE: 30,
    Subject.TECHNOLOGY_LIVELIHOOD: 20,
    Subject.PHYSICAL_EDUCATION: 20,
    Subject.COMMUNICATION: 30,
    Subject.MARINE: 40,
    Subject.AGRICULTURE: 30,
    Subject.FOOD_TECHNOLOGY: 30,
    Subject.PUBLIC_ADMINISTRATION: 25,
    Subject.CRIMINOLOGY: 30,
    Subject.DISASTER_MANAGEMENT: 20,
    Subject.BUSINESS: 30,
    Subject.SOCIAL_WORK: 20,
    Subject.TOURISM: 25,
}

# The Open Library subjects searched for each of ours, in order. A later one is
# used only when the earlier ones did not give enough books.
SEARCH_TERMS: dict[Subject, tuple[str, ...]] = {
    Subject.COMPUTING: (
        "computer programming",
        "computer science",
        "information technology",
        "database management",
    ),
    Subject.EDUCATION: ("classroom management", "effective teaching", "education"),
    Subject.ENGLISH: ("english language", "english literature"),
    Subject.MATHEMATICS: ("mathematics", "statistics"),
    Subject.GENERAL_SCIENCE: ("biology", "physics", "chemistry"),
    Subject.TECHNOLOGY_LIVELIHOOD: ("home economics", "industrial arts", "technical education"),
    Subject.PHYSICAL_EDUCATION: ("physical education", "sports"),
    Subject.COMMUNICATION: ("communication", "mass media", "journalism"),
    Subject.MARINE: ("marine biology", "fisheries", "aquaculture"),
    Subject.AGRICULTURE: ("agronomy", "forests and forestry"),
    Subject.FOOD_TECHNOLOGY: ("food science", "food technology"),
    Subject.PUBLIC_ADMINISTRATION: ("public administration",),
    Subject.CRIMINOLOGY: ("criminology", "criminal investigation"),
    Subject.DISASTER_MANAGEMENT: ("emergency management", "disaster relief"),
    Subject.BUSINESS: ("entrepreneurship", "small business"),
    Subject.SOCIAL_WORK: ("social work", "social service"),
    Subject.TOURISM: ("tourism", "hospitality industry"),
}

# These cover several fields, so each search word fills a share of the quota
# instead of the first one filling all of it.
SHARED: frozenset[Subject] = frozenset({Subject.GENERAL_SCIENCE, Subject.AGRICULTURE})

# Story books are wanted only here.
FICTION_ALLOWED: frozenset[Subject] = frozenset({Subject.ENGLISH})

MAX_AUTHORS = 3


def join_authors(names: list[Any]) -> str:
    """The first few authors, each name once, whatever its capital letters."""
    kept: dict[str, str] = {}
    for name in names:
        if isinstance(name, str) and (cleaned := clean_text(name)):
            kept.setdefault(cleaned.lower(), cleaned)
    return ", ".join(list(kept.values())[:MAX_AUTHORS])


def english_edition(doc: dict[str, Any]) -> dict[str, Any] | None:
    """The English edition in a search result.

    A result's own title is in the book's first language, which may not be English.
    """
    editions = doc.get("editions")
    found = editions.get("docs") if isinstance(editions, dict) else None
    for edition in found if isinstance(found, list) else []:
        if isinstance(edition, dict):
            languages = edition.get("language")
            if isinstance(languages, list) and "eng" in languages:
                return edition
    return None


def tidy_title(title: Any) -> Any:
    """Remove stray dots: "... Criminology" and "SOCIAL WORK THEORY."."""
    if not isinstance(title, str):
        return title
    title = re.sub(r"^(\.{2,}|…)", "", clean_text(title)).strip()
    words = title.split()
    # Short words and ones with other dots are abbreviations, such as "etc." or "U.S.A.".
    if words and words[-1].endswith(".") and words[-1].count(".") == 1:
        if len(words[-1]) > 4 and words[-1].lower() != "etc.":
            title = title[:-1].rstrip()
    return title


def usable_cover(value: Any) -> int | None:
    return value if type(value) is int and 0 < value <= 2_147_483_647 else None


def to_book(doc: Any, subject: Subject) -> ImportedBook | None:
    """One search result as a book, or None if it breaks a rule."""
    if not isinstance(doc, dict):
        return None
    names = doc.get("author_name")
    edition = english_edition(doc)
    if not isinstance(names, list) or edition is None:
        return None
    try:
        return ImportedBook(
            title=tidy_title(edition.get("title")),
            author=join_authors(names),
            subject=subject,
            ol_work_key=doc.get("key"),
            # A bad cover number is not a reason to lose the book.
            # The English edition's cover, or the book's general one.
            cover_id=usable_cover(edition.get("cover_i")) or usable_cover(doc.get("cover_i")),
        )
    except ValidationError:
        return None


def title_and_author(book: ImportedBook) -> tuple[str, str]:
    """Two books with the same value here count as the same book."""
    return book.title.lower(), book.author.lower()


class Collection:
    """The books kept so far. It refuses repeats, across every subject."""

    def __init__(self) -> None:
        self.books: list[ImportedBook] = []
        self.skipped: Counter[str] = Counter()
        self._keys: set[str] = set()
        self._names: set[tuple[str, str]] = set()

    def count(self, subject: Subject) -> int:
        return sum(book.subject == subject for book in self.books)

    def add(self, docs: Iterable[Any], subject: Subject, quota: int) -> None:
        """Keep good books from one answer until the subject is full."""
        found: list[ImportedBook] = []
        for doc in docs:
            book = to_book(doc, subject)
            if book is None:
                self.skipped["missing or wrong details"] += 1
            else:
                found.append(book)

        # Books with a cover go first. The order is otherwise unchanged.
        found.sort(key=lambda book: book.cover_id is None)

        kept = self.count(subject)
        for book in found:
            if kept >= quota:
                return
            if book.ol_work_key in self._keys or title_and_author(book) in self._names:
                self.skipped["repeated"] += 1
                continue
            self._keys.add(book.ol_work_key)
            self._names.add(title_and_author(book))
            self.books.append(book)
            kept += 1
