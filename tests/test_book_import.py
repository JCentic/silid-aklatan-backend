"""The Open Library import. These use a saved sample answer and never call Open Library."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.models.book import Subject
from app.services.book_import import QUOTAS, SEARCH_TERMS, SHARED, Collection, to_book
from scripts import fetch_books

SAMPLE = json.loads(
    (Path(__file__).parent / "data" / "open_library_search.json").read_text(encoding="utf-8")
)
SUBJECT = Subject.COMPUTING


def doc(number: int = 1, **changes: Any) -> dict[str, Any]:
    """A search result. `title` is the English edition's title."""
    title = changes.pop("title", f"Book {number}")
    edition = {"title": title, "language": ["eng"]}
    return {
        "key": f"/works/OL{number}W",
        "author_name": ["Ana Cruz"],
        "cover_i": number,
        "editions": {"docs": [edition]},
        **changes,
    }


def with_edition(**edition: Any) -> dict[str, Any]:
    return doc(editions={"docs": [{"title": "English Title", "language": ["eng"], **edition}]})


def mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def answers(request: httpx.Request) -> httpx.Response:
    """A different set of books for every search term."""
    terms = [term for group in SEARCH_TERMS.values() for term in group]
    term = request.url.params["q"].split('"')[1]
    start = terms.index(term) * 1000
    return httpx.Response(200, json={"docs": [doc(start + n) for n in range(1, 101)]})


# Cleaning


def test_the_sample_answer_becomes_books() -> None:
    books = [to_book(item, SUBJECT) for item in SAMPLE["docs"]]

    assert books[0].model_dump(mode="json") == {
        "title": "Automate the Boring Stuff with Python",
        "author": "Al Sweigart",
        "subject": SUBJECT.value,
        "ol_work_key": SAMPLE["docs"][0]["key"],
        "cover_id": SAMPLE["docs"][0]["cover_i"],
    }
    assert books[2].author == "Harold Abelson, Gerald Jay Sussman, Julie Sussman"


def test_the_english_title_and_cover_are_used() -> None:
    result = {**with_edition(cover_i=77), "title": "Das geheime Leben der Bäume"}

    book = to_book(result, SUBJECT)

    assert (book.title, book.cover_id) == ("English Title", 77)


def test_the_general_cover_is_used_when_the_edition_has_none() -> None:
    assert to_book(with_edition(), SUBJECT).cover_id == 1


def test_text_is_cleaned_like_staff_input() -> None:
    book = to_book(doc(title="  Clean \x00  Code ", author_name=[" A   B ", "  ", "C"]), SUBJECT)

    assert (book.title, book.author) == ("Clean Code", "A B, C")


def test_each_author_is_listed_once_and_only_three_are_kept() -> None:
    names = ["John Gray", "john  gray", "Ana Cruz", "Ben Santos", "Carl Reyes"]

    assert to_book(doc(author_name=names), SUBJECT).author == "John Gray, Ana Cruz, Ben Santos"


@pytest.mark.parametrize(
    "item",
    [
        "not a book",
        doc(title=None),
        doc(title="   "),
        doc(title=5),
        doc(title="x" * 301),
        doc(author_name=None),
        doc(author_name=[]),
        doc(author_name=["  "]),
        doc(author_name="Ana Cruz"),
        doc(author_name=["x" * 200, "y" * 200]),
        doc(key=None),
        doc(key="OL1W"),
        doc(key="/works/../../x"),
        doc(editions=None),
        doc(editions={"docs": []}),
        doc(editions={"docs": "none"}),
        with_edition(language=["ger"]),
        with_edition(language=None),
        with_edition(title=None),
    ],
)
def test_a_wrong_result_is_skipped(item: Any) -> None:
    assert to_book(item, SUBJECT) is None


@pytest.mark.parametrize("cover", [None, 0, -1, "5", True, 2**31])
def test_a_book_without_a_usable_cover_is_kept(cover: Any) -> None:
    assert to_book(doc(cover_i=cover), SUBJECT).cover_id is None


def test_repeats_are_skipped_across_subjects() -> None:
    collection = Collection()
    collection.add([doc(1)], SUBJECT, 10)

    collection.add(
        [doc(1, title="Other"), doc(2, title="BOOK  1", author_name=["ana cruz"]), doc(3)],
        Subject.MATHEMATICS,
        10,
    )

    assert [book.title for book in collection.books] == ["Book 1", "Book 3"]
    assert collection.skipped["repeated"] == 2


def test_covers_are_preferred_and_the_quota_is_kept() -> None:
    collection = Collection()

    collection.add([doc(1, cover_i=None), doc(2), doc(3)], SUBJECT, 2)

    assert [book.title for book in collection.books] == ["Book 2", "Book 3"]


def test_every_subject_has_a_quota_and_search_terms() -> None:
    assert set(QUOTAS) == set(SEARCH_TERMS) == set(Subject)
    assert sum(QUOTAS.values()) == 570


# Fetching


def test_a_full_fetch_fills_every_subject_slowly() -> None:
    requests: list[httpx.Request] = []
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return answers(request)

    collection = fetch_books.collect(mock_client(handler), sleep=waits.append, report=lambda _: None)

    assert len(collection.books) == 570
    # One search per subject, and one per search word where the quota is shared.
    assert len(requests) == len(Subject) + sum(len(SEARCH_TERMS[s]) - 1 for s in SHARED)
    assert len(waits) == len(requests) - 1 and min(waits) >= 1
    assert requests[0].url.params["fields"] == fetch_books.FIELDS
    assert "*" not in fetch_books.FIELDS
    assert requests[0].url.params["lang"] == "en"
    assert requests[0].url.params["q"] == (
        'subject:"computer programming" language:eng -subject:"fiction"'
    )


def test_story_books_are_left_out_except_for_english() -> None:
    queries: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params["q"]
        queries[query.split('"')[1]] = query
        return answers(request)

    fetch_books.collect(mock_client(handler), sleep=lambda _: None, report=lambda _: None)

    assert "fiction" not in queries["english language"]
    assert queries["biology"].endswith('-subject:"fiction"')


@pytest.mark.parametrize("subject", sorted(SHARED))
def test_a_shared_subject_uses_every_search_word(subject: Subject) -> None:
    terms: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        terms.append(request.url.params["q"].split('"')[1])
        return answers(request)

    collection = fetch_books.collect(
        mock_client(handler), sleep=lambda _: None, report=lambda _: None
    )

    assert set(SEARCH_TERMS[subject]) <= set(terms)
    assert collection.count(subject) == QUOTAS[subject]


def test_the_next_search_term_is_used_when_books_are_short() -> None:
    terms: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        terms.append(request.url.params["q"].split('"')[1])
        return httpx.Response(200, json={"docs": []})

    fetch_books.collect(mock_client(handler), sleep=lambda _: None, report=lambda _: None)

    assert terms == [term for subject in Subject for term in SEARCH_TERMS[subject]]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403),
        httpx.Response(429),
        httpx.Response(500),
        httpx.Response(302, headers={"Location": "https://example.com"}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"docs": "none"}),
        httpx.Response(200, json=[]),
    ],
)
def test_a_refusal_or_strange_answer_stops_at_once(
    tmp_path: Path, response: httpx.Response
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    output = tmp_path / "books.json"

    assert fetch_books.main(["--output", str(output)], client=mock_client(handler)) == 1
    assert len(requests) == 1
    assert list(tmp_path.iterdir()) == []


def test_a_network_failure_stops(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network", request=request)

    output = tmp_path / "books.json"

    assert fetch_books.main(["--output", str(output)], client=mock_client(handler)) == 1
    assert not output.exists()


def test_a_trial_saves_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_books, "SECONDS_BETWEEN_REQUESTS", 0)
    output = tmp_path / "data" / "trial.json"

    code = fetch_books.main(
        ["--per-subject", "3", "--output", str(output)], client=mock_client(answers)
    )

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert code == 0
    assert len(saved) == 3 * len(Subject)
    assert set(saved[0]) == {"title", "author", "subject", "ol_work_key", "cover_id"}


def test_an_existing_file_is_not_overwritten_by_mistake(tmp_path: Path) -> None:
    output = tmp_path / "books.json"
    output.write_text("checked by hand", encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("nothing should be asked")

    assert fetch_books.main(["--output", str(output)], client=mock_client(handler)) == 1
    assert output.read_text(encoding="utf-8") == "checked by hand"
