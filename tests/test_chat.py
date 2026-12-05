"""Chatbot tests. They use the local test database and a fake AI. Cloudflare is never called."""

import json
import logging
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Barrier

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_recommender
from app.main import app
from app.services import chat
from app.services.ai import AIUnavailableError, Candidate, Pick, cloudflare_recommender
from app.services.deadlines import PHILIPPINE_TIME, philippine_day
from app.services.rate_limit import RateLimiter, limiter
from tests.test_auth import USER_ID, bearer
from tests.test_borrowing import make_student, sample, statuses, while_locked
from tests.test_profiles import api, change, signed_in  # noqa: F401

PATH = "/chat/recommendations"
UNAVAILABLE = "The chatbot is not available right now. Use catalog search."
TOKEN = "secret-test-token"
BOOKS = [
    ("Fish Farming Basics", "Ana Cruz", "Marine Biology and Fisheries"),
    ("Python Programming", "Ben Reyes", "Computing and Information Technology"),
    ("Teaching Young Children", "Cora Santos", "Education and Teaching"),
    ("Old Fishing Guide", "Dan Lim", "Marine Biology and Fisheries"),
    ("Cooking at Home", "Eva Tan", "Food Technology"),
]


class FakeAI:
    """Remembers what it was asked. By default it picks the first book it is given."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[Candidate]]] = []
        self.picks: list[Pick] | None = None
        self.fails = False

    def __call__(self, message: str, books: list[Candidate]) -> list[Pick]:
        self.calls.append((message, books))
        if self.fails:
            raise AIUnavailableError
        if self.picks is not None:
            return self.picks
        return [Pick(book_id=books[0].id, reason="It fits.")]


@pytest.fixture
def ai() -> Iterator[FakeAI]:
    fake = FakeAI()
    app.dependency_overrides[get_recommender] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_recommender, None)


@pytest.fixture
def student(
    api: TestClient, database: Engine, ai: FakeAI, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> TestClient:
    """A client whose requests come from a student. Book 4 is retired."""
    with database.begin() as connection:
        for title, author, subject in BOOKS:
            connection.execute(
                text(
                    "INSERT INTO public.books (title, author, subject)"
                    " VALUES (:title, :author, :subject)"
                ),
                {"title": title, "author": author, "subject": subject},
            )
        connection.execute(text("UPDATE public.books SET is_retired = true WHERE id = 4"))
    api.headers.update(make_student(api, database, USER_ID, "private-student@dnsc.edu.ph", 1))
    # These tests send more than a few messages. The limit by the minute has its own tests.
    monkeypatch.setattr(get_settings(), "chat_per_minute", 60)
    return api


def ask(client: TestClient, message: str = "I want a book about fish", **options):
    return client.post(PATH, json={"message": message}, **options)


def used(database: Engine) -> list[tuple[date, int]]:
    with database.connect() as connection:
        rows = connection.execute(text("SELECT day, count FROM public.chat_usage ORDER BY day"))
        return [tuple(row) for row in rows]


def set_used(database: Engine, count: int, day: date | None = None) -> None:
    with database.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO public.chat_usage (profile_id, day, count)"
                " VALUES (:id, :day, :count)"
            ),
            {"id": USER_ID, "day": day or today(), "count": count},
        )


def today() -> date:
    return philippine_day(datetime.now(UTC))


# Who may use it


@pytest.mark.parametrize(
    ("headers", "status_code"),
    [({}, 401), (bearer("not-a-token"), 401), (signed_in(), 409)],
    ids=["no-token", "bad-token", "no-profile"],
)
def test_callers_without_a_profile_are_refused(
    api: TestClient, database: Engine, ai: FakeAI, headers: dict[str, str], status_code: int  # noqa: F811
) -> None:
    assert ask(api, headers=headers).status_code == status_code
    assert ai.calls == []


@pytest.mark.parametrize("change_to", ["role = 'librarian'", "role = 'admin'", "is_active = false"])
def test_staff_and_inactive_accounts_are_refused(
    student: TestClient, database: Engine, ai: FakeAI, change_to: str
) -> None:
    change(database, change_to)

    assert ask(student).status_code == 403
    assert ai.calls == []
    assert used(database) == []


def test_no_student_id_is_needed(student: TestClient, database: Engine) -> None:
    change(database, "student_id = NULL")

    assert ask(student).status_code == 200


def test_an_overdue_student_may_ask(student: TestClient, database: Engine) -> None:
    sample(database, 5, status="Borrowed")
    with database.begin() as connection:
        connection.execute(text("UPDATE public.transactions SET due_at = now() - interval '2 days'"))

    assert ask(student).status_code == 200


# The request


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": ""},
        {"message": "   "},
        {"message": "a" * 301},
        {"message": 5},
        {"message": "fish", "limit": 100},
    ],
)
def test_wrong_input_is_refused(
    student: TestClient, database: Engine, ai: FakeAI, body: dict
) -> None:
    assert student.post(PATH, json=body).status_code == 422
    assert ai.calls == []
    assert used(database) == []


def test_the_longest_message_is_accepted(student: TestClient) -> None:
    assert ask(student, ("fish " * 60).strip().ljust(300, "a")).status_code == 200


@pytest.mark.parametrize(
    ("message", "cleaned"),
    [
        ("fish for juan.cruz@dnsc.edu.ph please", "fish for please"),
        ("my ID is 2023-00123, fish", "my ID is , fish"),
        ("20230012345 fish", "fish"),
        ("fish books from 2024", "fish books from 2024"),
        ("fish top 10", "fish top 10"),
    ],
)
def test_personal_details_are_removed(message: str, cleaned: str) -> None:
    assert chat.remove_personal_details(message) == cleaned


def test_the_ai_gets_only_the_clean_request_and_book_names(
    student: TestClient, ai: FakeAI
) -> None:
    ask(student, "fish farming, juan@dnsc.edu.ph 2023-00123")

    message, books = ai.calls[0]
    assert message == "fish farming,"
    assert books[0] == Candidate(1, "Fish Farming Basics", "Ana Cruz", "Marine Biology and Fisheries")


# The search


@pytest.mark.parametrize(
    ("message", "found"),
    [
        ("fish", [1]),
        ("python or cooking", [5, 2]),
        ("anything by Santos", [3]),
        ("computing", [2]),
        ("children who are taught", [3]),
    ],
    ids=["title", "any-word", "author", "subject", "word-forms"],
)
def test_any_word_matches_and_retired_books_are_left_out(
    student: TestClient, ai: FakeAI, message: str, found: list[int]
) -> None:
    assert ask(student, message).status_code == 200

    assert sorted(book.id for book in ai.calls[0][1]) == sorted(found)


def add_book(database: Engine, title: str, subject: str = "Mathematics") -> None:
    with database.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO public.books (title, author, subject)"
                " VALUES (:title, 'Ana Cruz', :subject)"
            ),
            {"title": title, "subject": subject},
        )


def sent(ai: FakeAI) -> list[str]:
    return [book.title for book in ai.calls[0][1]]


def test_a_word_also_finds_longer_words_and_exact_matches_come_first(
    student: TestClient, database: Engine, ai: FakeAI
) -> None:
    # Only the longer word, and its title sorts first.
    add_book(database, "About the Sea", "Marine Biology and Fisheries")
    add_book(database, "Zebra Fish")

    ask(student, "fish")

    assert sent(ai)[-1] == "About the Sea"
    assert sorted(sent(ai)[:2]) == ["Fish Farming Basics", "Zebra Fish"]
    assert len(sent(ai)) == 3


def test_the_root_of_a_word_is_widened(
    student: TestClient, database: Engine, ai: FakeAI
) -> None:
    add_book(database, "Mathematical Puzzles", "Education and Teaching")

    # "maths" has the root "math", which has four letters.
    ask(student, "maths")

    assert sent(ai) == ["Mathematical Puzzles"]


@pytest.mark.parametrize("message", ["cars", "art", "car"])
def test_a_short_root_is_not_widened(
    student: TestClient, database: Engine, ai: FakeAI, message: str
) -> None:
    add_book(database, "Career Guide for the Carnivore Artist")

    assert ask(student, message).json()["message"] == chat.NOTHING_FOUND
    assert ai.calls == []


def test_a_number_is_not_widened(student: TestClient, database: Engine, ai: FakeAI) -> None:
    add_book(database, "Records 20245")

    assert ask(student, "2024").json()["message"] == chat.NOTHING_FOUND


def test_a_retired_book_is_not_found_by_a_longer_word(
    student: TestClient, database: Engine, ai: FakeAI
) -> None:
    # Book 4 is retired and has "Fishing" and "Fisheries".
    ask(student, "fish")

    assert sent(ai) == ["Fish Farming Basics"]


def test_the_best_matches_come_first_and_only_twenty_are_sent(
    student: TestClient, database: Engine, ai: FakeAI
) -> None:
    with database.begin() as connection:
        for number in range(25):
            connection.execute(
                text(
                    "INSERT INTO public.books (title, author, subject)"
                    " VALUES (:title, 'Ana Cruz', 'Mathematics')"
                ),
                {"title": f"Algebra {number}"},
            )
        connection.execute(
            text(
                "INSERT INTO public.books (title, author, subject)"
                " VALUES ('Zebra Algebra Geometry', 'Ana Cruz', 'Mathematics')"
            )
        )

    ask(student, "algebra geometry")

    books = ai.calls[0][1]
    assert len(books) == 20
    assert books[0].title == "Zebra Algebra Geometry"


@pytest.mark.parametrize(
    "message",
    ["astronomy", "the and of", "I want a book", "!!! ???", "juan@dnsc.edu.ph", "' | & ! :*"],
)
def test_no_match_means_no_ai_call_and_no_count(
    student: TestClient, database: Engine, ai: FakeAI, message: str
) -> None:
    response = ask(student, message)

    assert response.json() == {
        "recommendations": [],
        "message": chat.NOTHING_FOUND,
        "remaining_today": 5,
    }
    assert ai.calls == []
    assert used(database) == []


# The answer


def test_a_recommendation(student: TestClient, database: Engine) -> None:
    sample(database, 1)

    response = ask(student)

    assert response.status_code == 200
    answer = response.json()
    assert answer["message"] is None
    assert answer["remaining_today"] == 4
    recommendation = answer["recommendations"][0]
    assert recommendation["reason"] == "It fits."
    assert recommendation["book"]["title"] == "Fish Farming Basics"
    assert recommendation["book"]["copies_available"] == 4
    assert used(database) == [(today(), 1)]
    # Nothing else changed.
    assert statuses(database) == ["Requested"]


def test_made_up_and_repeated_books_are_dropped(student: TestClient, ai: FakeAI) -> None:
    ai.picks = [
        Pick(book_id=99, reason="Made up"),
        Pick(book_id=4, reason="Retired"),
        Pick(book_id=3, reason="Not a match"),
        Pick(book_id=1, reason="  Good\n  book  " + "x" * 400),
        Pick(book_id=1, reason="Again"),
    ]

    recommendations = ask(student, "fish").json()["recommendations"]

    assert [item["book"]["id"] for item in recommendations] == [1]
    assert recommendations[0]["reason"].startswith("Good book x")
    assert len(recommendations[0]["reason"]) == 300


def test_at_most_three_books(student: TestClient, ai: FakeAI) -> None:
    ai.picks = [Pick(book_id=number, reason="Yes") for number in (1, 2, 3, 5)]

    answer = ask(student, "fish python teaching cooking").json()

    assert [item["book"]["id"] for item in answer["recommendations"]] == [1, 2, 3]


def test_an_answer_with_no_usable_book_still_counts(
    student: TestClient, database: Engine, ai: FakeAI
) -> None:
    ai.picks = [Pick(book_id=99, reason="Made up")]

    answer = ask(student).json()

    assert answer == {"recommendations": [], "message": chat.NOTHING_CHOSEN, "remaining_today": 4}
    assert used(database) == [(today(), 1)]


# The daily limit


def test_five_requests_a_day(student: TestClient, database: Engine, ai: FakeAI) -> None:
    assert [ask(student).json()["remaining_today"] for _ in range(5)] == [4, 3, 2, 1, 0]

    response = ask(student)

    assert response.status_code == 429
    assert response.json() == {"detail": "You have used today's 5 chatbot requests"}
    assert len(ai.calls) == 5
    assert used(database) == [(today(), 5)]
    # A search with no match says so, and still shows nothing is left.
    assert ask(student, "astronomy").json()["remaining_today"] == 0


def test_the_limit_is_a_setting(student: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "chat_daily_limit", 1)

    assert ask(student).status_code == 200
    assert ask(student).json() == {"detail": "You have used today's 1 chatbot requests"}


def test_each_student_has_their_own_limit(student: TestClient, database: Engine) -> None:
    set_used(database, 5)
    other = make_student(
        student, database, str(uuid.UUID(int=7)), "student7@dnsc.edu.ph", 7
    )

    assert ask(student, headers=other).json()["remaining_today"] == 4


def test_yesterdays_requests_do_not_count(student: TestClient, database: Engine) -> None:
    set_used(database, 5, today() - timedelta(days=1))

    assert ask(student).json()["remaining_today"] == 4


@pytest.mark.parametrize(
    ("hour", "day"),
    [(23, 5), (0, 6)],
    ids=["before-midnight", "after-midnight"],
)
def test_the_day_changes_at_philippine_midnight(
    student: TestClient, database: Engine, ai: FakeAI, hour: int, day: int
) -> None:
    now = datetime(2026, 12, day, hour, 30, tzinfo=PHILIPPINE_TIME).astimezone(UTC)

    with Session(database) as db:
        chat.recommend(db, uuid.UUID(USER_ID), "fish", ai, 5, 50, now)

    assert used(database) == [(date(2026, 12, day), 1)]


def test_a_failed_call_does_not_count(student: TestClient, database: Engine, ai: FakeAI) -> None:
    set_used(database, 4)
    ai.fails = True

    response = ask(student)

    assert response.status_code == 503
    assert response.json() == {"detail": UNAVAILABLE}
    assert used(database) == [(today(), 4)]
    ai.fails = False
    assert ask(student).json()["remaining_today"] == 0


def test_without_cloudflare_settings_only_the_chatbot_is_off(
    student: TestClient, database: Engine
) -> None:
    app.dependency_overrides.pop(get_recommender)

    assert ask(student).json() == {"detail": UNAVAILABLE}
    assert ask(student).status_code == 503
    assert used(database) == []
    assert student.get("/books").status_code == 200


def test_nothing_is_held_while_the_ai_answers(student: TestClient, database: Engine) -> None:
    seen = []

    with Session(database) as db:

        def check(message: str, books: list[Candidate]) -> list[Pick]:
            seen.append(db.in_transaction())
            return []

        chat.recommend(db, uuid.UUID(USER_ID), "fish", check, 5, 50)

    assert seen == [False]


def test_two_requests_at_the_same_moment_for_the_last_one(
    student: TestClient, database: Engine
) -> None:
    barrier = Barrier(2)

    def attempt(_: int) -> bool:
        with Session(database) as db:
            barrier.wait()
            try:
                chat.count_request(db, uuid.UUID(USER_ID), datetime.now(UTC), 1, 50)
            except chat.DailyLimitError:
                return False
            return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == [False, True]
    assert used(database) == [(today(), 1)]


def test_the_limit_is_checked_after_waiting_for_the_count(
    student: TestClient, database: Engine
) -> None:
    set_used(database, 4)

    def use_the_last_one(connection) -> None:
        connection.execute(text("UPDATE public.chat_usage SET count = 5"))

    with pytest.raises(chat.DailyLimitError):
        while_locked(
            database,
            "SELECT count FROM public.chat_usage FOR UPDATE",
            use_the_last_one,
            lambda db: chat.count_request(db, uuid.UUID(USER_ID), datetime.now(UTC), 5, 50),
        )
    assert used(database) == [(today(), 5)]


# The limit for everyone together


def total(database: Engine) -> list[tuple[date, int]]:
    with database.connect() as connection:
        rows = connection.execute(text("SELECT day, count FROM public.chat_daily_totals ORDER BY day"))
        return [tuple(row) for row in rows]


def another_student(client: TestClient, database: Engine, number: int = 7) -> dict[str, str]:
    return make_student(
        client, database, str(uuid.UUID(int=number)), f"student{number}@dnsc.edu.ph", number
    )


def test_everyone_shares_a_daily_limit(
    student: TestClient, database: Engine, ai: FakeAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "chat_system_daily_limit", 2)
    other = another_student(student, database)
    assert ask(student).status_code == 200
    assert ask(student, headers=other).status_code == 200

    response = ask(student)

    assert response.status_code == 503
    assert response.json() == {
        "detail": "The chatbot has reached today's limit for everyone. Use catalog search."
    }
    assert len(ai.calls) == 2
    assert total(database) == [(datetime.now(UTC).date(), 2)]
    # The refused request did not use up one of the student's own.
    assert sorted(count for _, count in used(database)) == [1, 1]


def test_a_failed_call_still_counts_for_everyone(
    student: TestClient, database: Engine, ai: FakeAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "chat_system_daily_limit", 3)
    ai.fails = True

    answers = [ask(student).status_code for _ in range(6)]

    assert answers == [503] * 6
    assert len(ai.calls) == 3
    assert [count for _, count in used(database)] == [0]
    assert [count for _, count in total(database)] == [3]


@pytest.mark.parametrize(("hour", "day"), [(7, 4), (8, 5)], ids=["before-8", "after-8"])
def test_everyones_day_changes_at_8_in_the_morning(
    student: TestClient, database: Engine, ai: FakeAI, hour: int, day: int
) -> None:
    now = datetime(2026, 12, 5, hour, 30, tzinfo=PHILIPPINE_TIME)

    with Session(database) as db:
        chat.recommend(db, uuid.UUID(USER_ID), "fish", ai, 5, 50, now)

    assert total(database) == [(date(2026, 12, day), 1)]


def test_two_students_at_the_same_moment_for_everyones_last_one(
    student: TestClient, database: Engine
) -> None:
    another_student(student, database)
    barrier = Barrier(2)

    def attempt(user_id: str) -> bool:
        with Session(database) as db:
            barrier.wait()
            try:
                chat.count_request(db, uuid.UUID(user_id), datetime.now(UTC), 5, 1)
            except chat.SystemLimitError:
                return False
            return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, [USER_ID, str(uuid.UUID(int=7))])) == [False, True]
    assert [count for _, count in used(database)] == [1]
    assert [count for _, count in total(database)] == [1]


# The limit by the minute


def test_three_chatbot_messages_a_minute(
    student: TestClient, database: Engine, ai: FakeAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "chat_per_minute", 3)
    assert [ask(student).status_code for _ in range(3)] == [200] * 3

    response = ask(student)

    assert response.status_code == 429
    assert response.json() == {"detail": "Too many chatbot messages. Please wait a moment."}
    assert 1 <= int(response.headers["Retry-After"]) <= 60
    assert len(ai.calls) == 3
    assert [count for _, count in used(database)] == [3]
    # Only the chatbot waits, and only for this student.
    assert student.get("/books").status_code == 200
    assert ask(student, headers=another_student(student, database)).status_code == 200


def test_every_endpoint_has_a_limit_by_the_minute(
    student: TestClient, database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = another_student(student, database)
    limiter.clear()
    monkeypatch.setattr(get_settings(), "requests_per_minute", 3)
    assert [student.get(path).status_code for path in ("/books", "/me", "/auth/me")] == [200] * 3

    for method, path in (("GET", "/books"), ("GET", "/me/borrowings"), ("POST", PATH)):
        response = student.request(method, path, json={"message": "fish"})
        assert response.status_code == 429
        assert response.json() == {"detail": "Too many requests. Please wait a moment."}

    assert student.get("/books", headers=other).status_code == 200
    assert student.get("/health").status_code == 200


def test_a_bad_token_uses_no_limit(
    student: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter.clear()
    monkeypatch.setattr(get_settings(), "requests_per_minute", 1)

    assert [student.get("/books", headers=bearer("nope")).status_code for _ in range(3)] == [401] * 3
    assert student.get("/books").status_code == 200


def test_the_frontend_can_read_how_long_to_wait(
    student: TestClient, monkeypatch: pytest.MonkeyPatch, allowed_origin: str
) -> None:
    limiter.clear()
    monkeypatch.setattr(get_settings(), "requests_per_minute", 1)
    student.get("/books")

    response = student.get("/books", headers={"Origin": allowed_origin})

    assert response.status_code == 429
    assert response.headers["Access-Control-Expose-Headers"] == "Retry-After"


def test_the_minute_moves_with_time() -> None:
    now = [1000.0]
    counter = RateLimiter(clock=lambda: now[0])

    assert [counter.wait_seconds("a", 2) for _ in range(2)] == [0, 0]
    assert counter.wait_seconds("a", 2) == 60
    now[0] += 59.5
    assert counter.wait_seconds("a", 2) == 1
    now[0] += 0.5
    assert counter.wait_seconds("a", 2) == 0


def test_quiet_accounts_are_forgotten() -> None:
    now = [1000.0]
    counter = RateLimiter(clock=lambda: now[0])
    counter.wait_seconds("a", 5)
    now[0] += 120

    counter.wait_seconds("b", 5)

    assert list(counter.calls) == ["b"]


def test_calls_at_the_same_moment_cannot_pass_the_limit() -> None:
    counter = RateLimiter()

    with ThreadPoolExecutor(max_workers=8) as pool:
        waits = list(pool.map(lambda _: counter.wait_seconds("a", 50), range(200)))

    assert waits.count(0) == 50


def test_the_message_is_not_saved_or_logged(
    student: TestClient, database: Engine, ai: FakeAI, caplog: pytest.LogCaptureFixture
) -> None:
    ai.fails = True
    with caplog.at_level(logging.DEBUG):
        ask(student, "fish secretword")

    assert "secretword" not in caplog.text
    with database.connect() as connection:
        columns = connection.scalars(
            text(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'chat_usage' ORDER BY column_name"
            )
        ).all()
    assert list(columns) == ["count", "day", "profile_id"]


@pytest.mark.parametrize("table", ["chat_usage", "chat_daily_totals"])
def test_rls_is_on_for_the_chat_tables(database: Engine, table: str) -> None:
    with database.connect() as connection:
        assert connection.scalar(
            text(
                "SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(:name)"
            ),
            {"name": f"public.{table}"},
        )


# The call to Cloudflare, with a pretend server


CANDIDATES = [Candidate(1, "Fish Farming Basics", "Ana Cruz", "Marine Biology and Fisheries")]
PICKED = {"recommendations": [{"book_id": 1, "reason": "About fish."}]}


def recommender(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return cloudflare_recommender("account123", TOKEN, "@cf/meta/test-model", client)


def reply(response: object) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "errors": [], "result": {"response": response}})


@pytest.mark.parametrize("shape", [PICKED, json.dumps(PICKED)], ids=["object", "text"])
def test_the_call_to_cloudflare(shape: object) -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return reply(shape)

    picks = recommender(handler)("fish", CANDIDATES)

    assert picks == [Pick(book_id=1, reason="About fish.")]
    request = sent[0]
    assert str(request.url) == (
        "https://api.cloudflare.com/client/v4/accounts/account123/ai/run/@cf/meta/test-model"
    )
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    body = json.loads(request.content)
    assert body["response_format"]["type"] == "json_schema"
    assert body["max_tokens"] == 400
    assert json.loads(body["messages"][1]["content"]) == {
        "request": "fish",
        "books": [
            {
                "id": 1,
                "title": "Fish Farming Basics",
                "author": "Ana Cruz",
                "subject": "Marine Biology and Fisheries",
            }
        ],
    }


def timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("too slow", request=request)


def no_connection(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("no network", request=request)


@pytest.mark.parametrize(
    "handler",
    [
        timeout,
        no_connection,
        lambda request: httpx.Response(401),
        lambda request: httpx.Response(429),
        lambda request: httpx.Response(500),
        lambda request: httpx.Response(302, headers={"Location": "https://example.com"}),
        lambda request: httpx.Response(200, text="<html>"),
        lambda request: httpx.Response(200, json=[]),
        lambda request: httpx.Response(200, json={"success": False, "errors": ["no"]}),
        lambda request: httpx.Response(200, json={"success": True, "result": None}),
        lambda request: reply("Here are some books"),
        lambda request: reply({"books": []}),
        lambda request: reply({"recommendations": [{"book_id": "1", "reason": "x"}]}),
        lambda request: reply({"recommendations": [{"book_id": 1}]}),
    ],
)
def test_a_bad_reply_means_unavailable(handler, caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(AIUnavailableError):
        recommender(handler)("secretword", CANDIDATES)

    assert "The AI request failed" in caplog.text
    for secret in (TOKEN, "secretword", "account123"):
        assert secret not in "".join(
            record.getMessage() for record in caplog.records if record.name == "app.chat"
        )


def settings(**values) -> Settings:
    return Settings(
        _env_file=None,
        allowed_origins=[],
        database_url="postgresql+psycopg://user:password@localhost/name",
        supabase_url="https://example.supabase.co",
        **values,
    )


@pytest.mark.parametrize(
    ("account", "token", "ready"),
    [("abc", "def", True), ("", "def", False), ("abc", "  ", False), (None, None, False)],
)
def test_both_cloudflare_settings_are_needed(account, token, ready: bool) -> None:
    made = get_recommender(settings(cloudflare_account_id=account, cloudflare_api_token=token))

    assert (made is not None) is ready


def test_the_token_is_not_shown_with_the_settings() -> None:
    assert TOKEN not in repr(settings(cloudflare_api_token=TOKEN))


@pytest.mark.parametrize("limit", [0, 101])
def test_the_daily_limit_has_limits(limit: int) -> None:
    with pytest.raises(ValidationError):
        settings(chat_daily_limit=limit)
