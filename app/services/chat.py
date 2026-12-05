"""Book recommendations: clean the request, search the catalog, ask the AI.

The chatbot only reads books. It never changes books or borrow records.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.orm import Session

from app.models.book import Book
from app.models.chat import ChatDailyTotal, ChatUsage
from app.schemas.book import BookOut, clean_text
from app.services.ai import AIUnavailableError, Candidate, Pick, Recommender
from app.services.deadlines import philippine_day

# How many matching books the AI may choose from, and how many it may answer with.
MAX_CANDIDATES = 20
MAX_RECOMMENDATIONS = 3
MAX_REASON_LENGTH = 300
# A word also matches longer words when its root has at least this many letters.
# Shorter roots catch too much: "cars" would find "Career".
MIN_ROOT_LENGTH = 4

NOTHING_FOUND = "No matching book was found. Try other words, or use catalog search."
NOTHING_CHOSEN = "No good match was found. Try other words, or use catalog search."

EMAIL = re.compile(r"\S+@\S+")
# Digits and dashes with 5 or more digits. Years such as 2026 are kept.
ID_NUMBER = re.compile(r"\d(?:-*\d){4,}")
WORD = re.compile(r"[^\W_]+")
# Words people use to ask, which say nothing about the book.
FILLER = frozenset(
    "book books find give help learn looking need please read reading recommend some"
    " something suggest want".split()
)


class DailyLimitError(Exception):
    """The student has used all of today's requests."""


class SystemLimitError(Exception):
    """The AI has been called as often as allowed today, for everyone together."""


@dataclass(frozen=True)
class Recommendation:
    book: BookOut
    reason: str


@dataclass(frozen=True)
class ChatResult:
    recommendations: list[Recommendation]
    message: str | None
    remaining_today: int


def remove_personal_details(message: str) -> str:
    """Take out emails and ID-like numbers. This will not catch everything."""
    return clean_text(ID_NUMBER.sub(" ", EMAIL.sub(" ", message)))


def search_words(message: str) -> list[str]:
    words = dict.fromkeys(WORD.findall(message.lower()))
    return [word for word in words if word not in FILLER]


def long_rooted(db: Session, words: list[str]) -> set[str]:
    """The words whose root, as PostgreSQL makes it, is long enough to widen."""
    word = func.unnest(cast(words, ARRAY(Text))).column_valued("word")
    root = func.tsvector_to_array(func.to_tsvector("english", word), type_=ARRAY(Text))[1]
    return set(db.scalars(select(word).where(func.length(root) >= MIN_ROOT_LENGTH)))


def find_candidates(db: Session, message: str) -> list[BookOut]:
    """The best matches for any of the words, in title, author, and subject.

    A word also matches words that begin with its root, so "fish" finds "Fisheries".
    Books with the words themselves come first.
    """
    words = search_words(message)
    if not words:
        return []
    document = func.to_tsvector("english", func.concat_ws(" ", Book.title, Book.author, Book.subject))
    # Only letters and digits are in the words, so they cannot change the query.
    exact = func.to_tsquery("english", " | ".join(words))
    widen = long_rooted(db, [word for word in words if not word.isdigit()])
    wide = func.to_tsquery(
        "english", " | ".join(f"{word}:*" if word in widen else word for word in words)
    )
    books = db.scalars(
        select(Book)
        .where(Book.is_retired.is_(False), document.bool_op("@@")(wide))
        .order_by(
            document.bool_op("@@")(exact).desc(),
            func.ts_rank(document, exact).desc(),
            func.ts_rank(document, wide).desc(),
            func.lower(Book.title),
            Book.id,
        )
        .limit(MAX_CANDIDATES)
    ).all()
    # Copied out, so nothing has to be read again while the AI is answering.
    return [BookOut.model_validate(book) for book in books]


def used_on(db: Session, profile_id: uuid.UUID, day: date) -> int:
    return (
        db.scalar(
            select(ChatUsage.count).where(ChatUsage.profile_id == profile_id, ChatUsage.day == day)
        )
        or 0
    )


def add_one(db: Session, table: type[ChatUsage | ChatDailyTotal], limit: int, **row) -> int | None:
    """Add one to a day's count, unless it has reached the limit. Returns the new count.

    One database statement checks the limit and adds, so requests that arrive at
    the same moment cannot pass it.
    """
    return db.scalar(
        insert(table)
        .values(**row, count=1)
        .on_conflict_do_update(
            index_elements=list(table.__table__.primary_key),
            set_={"count": table.count + 1},
            where=table.count < limit,
        )
        .returning(table.count)
    )


def count_request(
    db: Session, profile_id: uuid.UUID, now: datetime, daily_limit: int, system_limit: int
) -> int:
    """Count one AI call for the student and for everyone, and save both or neither.

    Returns how many the student has used today. The student's day is the
    Philippine one. Everyone's day is the UTC one, which is when Cloudflare's free
    amount starts again (8:00 AM in the Philippines).
    """
    used = add_one(db, ChatUsage, daily_limit, profile_id=profile_id, day=philippine_day(now))
    if used is None:
        db.rollback()
        raise DailyLimitError
    if add_one(db, ChatDailyTotal, system_limit, day=now.astimezone(UTC).date()) is None:
        db.rollback()
        raise SystemLimitError
    db.commit()
    return used


def give_back(db: Session, profile_id: uuid.UUID, day: date) -> None:
    """A request that got no answer does not count for the student.

    It still counts for everyone, because the AI may have used some of the free amount.
    """
    db.execute(
        update(ChatUsage)
        .where(ChatUsage.profile_id == profile_id, ChatUsage.day == day, ChatUsage.count > 0)
        .values(count=ChatUsage.count - 1)
    )
    db.commit()


def choose(picks: list[Pick], books: list[BookOut]) -> list[Recommendation]:
    """Keep only books that were sent, once each. Book details come from the database."""
    unused = {book.id: book for book in books}
    chosen = []
    for pick in picks:
        book = unused.pop(pick.book_id, None)
        if book is not None:
            reason = clean_text(pick.reason)[:MAX_REASON_LENGTH]
            chosen.append(Recommendation(book=book, reason=reason))
    return chosen[:MAX_RECOMMENDATIONS]


def recommend(
    db: Session,
    profile_id: uuid.UUID,
    message: str,
    ask: Recommender,
    daily_limit: int,
    system_limit: int,
    now: datetime | None = None,
) -> ChatResult:
    now = now or datetime.now(UTC)
    day = philippine_day(now)
    request = remove_personal_details(message)
    books = find_candidates(db, request)
    if not books:
        remaining = max(daily_limit - used_on(db, profile_id, day), 0)
        db.rollback()
        return ChatResult([], NOTHING_FOUND, remaining)

    # This commits, so no lock or connection is held while the AI is answering.
    used = count_request(db, profile_id, now, daily_limit, system_limit)
    candidates = [
        Candidate(id=book.id, title=book.title, author=book.author, subject=book.subject)
        for book in books
    ]
    try:
        picks = ask(request, candidates)
    except AIUnavailableError:
        give_back(db, profile_id, day)
        raise

    chosen = choose(picks, books)
    return ChatResult(chosen, None if chosen else NOTHING_CHOSEN, daily_limit - used)
