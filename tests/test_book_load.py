"""Loading the data file. These use the local test database."""

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text

from app.models.book import Subject
from app.services.book_import import tidy_title
from scripts import load_books

SUBJECT = Subject.COMPUTING.value


def record(number: int = 1, **changes: Any) -> dict[str, Any]:
    return {
        "title": f"Book {number}",
        "author": "Ana Cruz",
        "subject": SUBJECT,
        "ol_work_key": f"/works/OL{number}W",
        "cover_id": number,
        **changes,
    }


def data_file(tmp_path: Path, records: Any) -> Path:
    path = tmp_path / "books.json"
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def load(path: Path, database: Engine) -> int:
    return load_books.main(["--file", str(path)], engine=database)


def saved(database: Engine) -> list[tuple]:
    with database.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT title, author, ol_work_key, cover_id, copies_total, is_retired"
                " FROM public.books ORDER BY id"
            )
        )
        return [tuple(row) for row in rows]


def test_books_are_loaded_once(
    tmp_path: Path, database: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    path = data_file(tmp_path, [record(1), record(2, cover_id=None)])

    assert load(path, database) == 0
    assert "Added 2. Skipped 0" in capsys.readouterr().out
    assert load(path, database) == 0
    assert "Added 0. Skipped 2" in capsys.readouterr().out

    assert saved(database) == [
        ("Book 1", "Ana Cruz", "/works/OL1W", 1, 5, False),
        ("Book 2", "Ana Cruz", "/works/OL2W", None, 5, False),
    ]


def test_edited_retired_and_hand_added_books_are_left_alone(
    tmp_path: Path, database: Engine
) -> None:
    load(data_file(tmp_path, [record(1)]), database)
    with database.begin() as connection:
        connection.execute(text("UPDATE public.books SET title = 'Edited', is_retired = true"))
        connection.execute(
            text(
                "INSERT INTO public.books (title, author, subject, is_retired)"
                " VALUES ('By Hand', 'Ana Cruz', :subject, true)"
            ),
            {"subject": SUBJECT},
        )

    path = data_file(
        tmp_path, [record(1), record(2, title="  BY   hand ", author="ana cruz"), record(3)]
    )

    assert load(path, database) == 0
    assert saved(database) == [
        ("Edited", "Ana Cruz", "/works/OL1W", 1, 5, True),
        ("By Hand", "Ana Cruz", None, None, 5, True),
        ("Book 3", "Ana Cruz", "/works/OL3W", 3, 5, False),
    ]


def test_repeats_inside_the_file_are_added_once(tmp_path: Path, database: Engine) -> None:
    path = data_file(tmp_path, [record(1), record(1, title="Other"), record(2, title="BOOK 1")])

    assert load(path, database) == 0
    assert len(saved(database)) == 1


@pytest.mark.parametrize(
    "wrong",
    [
        record(2, title=" "),
        record(2, subject="Astrology"),
        record(2, ol_work_key="OL2W"),
        record(2, cover_id="2"),
        record(2, copies_total=50),
        "not a book",
    ],
)
def test_one_wrong_record_stops_the_whole_load(
    tmp_path: Path, database: Engine, wrong: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert load(data_file(tmp_path, [record(1), wrong]), database) == 1
    assert "Book number 2" in capsys.readouterr().err
    assert saved(database) == []


@pytest.mark.parametrize("content", ["{", '{"books": []}'])
def test_a_broken_file_is_refused(tmp_path: Path, database: Engine, content: str) -> None:
    path = tmp_path / "books.json"
    path.write_text(content, encoding="utf-8")

    assert load(path, database) == 1
    assert load(tmp_path / "missing.json", database) == 1


def test_a_database_failure_saves_nothing(
    tmp_path: Path, database: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    path = data_file(tmp_path, [record(1), record(2, title="Boom")])
    with database.begin() as connection:
        connection.execute(
            text("ALTER TABLE public.books ADD CONSTRAINT ck_test CHECK (title <> 'Boom')")
        )
    try:
        assert load(path, database) == 1
        assert saved(database) == []
    finally:
        with database.begin() as connection:
            connection.execute(text("ALTER TABLE public.books DROP CONSTRAINT ck_test"))
    assert "Nothing was loaded" in capsys.readouterr().err


def test_a_remote_database_needs_permission(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Nothing connects: the address is refused first.
    remote = create_engine("postgresql+psycopg://user:secret-word@db.example.com:5432/library")

    assert load(data_file(tmp_path, [record(1)]), remote) == 1

    printed = "".join(capsys.readouterr())
    assert "--allow-remote" in printed
    assert "secret-word" not in printed and "example.com" not in printed


@pytest.mark.parametrize(
    ("title", "tidied"),
    [
        ("... Criminology", "Criminology"),
        ("… Criminology", "Criminology"),
        ("MODERN SOCIAL WORK THEORY.", "MODERN SOCIAL WORK THEORY"),
        (".NET Programming", ".NET Programming"),
        ("Made in the U.S.A.", "Made in the U.S.A."),
        ("Cats, dogs, etc.", "Cats, dogs, etc."),
        ("Henry Ford, Jr.", "Henry Ford, Jr."),
        ("And then...", "And then..."),
    ],
)
def test_stray_dots_are_removed(title: str, tidied: str) -> None:
    assert tidy_title(title) == tidied
