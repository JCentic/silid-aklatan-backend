# Silid Aklatan Backend

The FastAPI backend of Silid Aklatan: Web-Based Library Borrowing System. The frontend has its own repository. The plans are in `docs/`.

## Requirements
- Python 3.14

## Set up (once)
Run these in PowerShell, from this folder.

```powershell
py -3.14 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Settings
Make your local settings file once. This replaces an existing `.env`.

```powershell
Copy-Item .env.example .env
```

| Setting | Needed | What it is |
|---|---|---|
| `ALLOWED_ORIGINS` | Yes | A JSON list of frontend addresses that may call the API from a browser, such as `["http://localhost:3000"]`. No `*`, and no `/` at the end. |
| `DATABASE_URL` | Yes | The database the app and migrations use. On your computer, the local development database. It starts with `postgresql+psycopg://`. |
| `TEST_DATABASE_URL` | For tests | A database only for tests. It must be on this computer, and its name must end in `_test`. |
| `SUPABASE_URL` | Yes | The Supabase project URL, such as `https://your-project-ref.supabase.co`. It starts with `https://`, with no path and no `/` at the end. |
| `BORROW_DAYS` | No | How many days after handover a book is due. 7 if left out; 1 to 30. |
| `PICKUP_DAYS` | No | A record marked ready may be picked up until the end of this many days later. 2 if left out; 1 to 14. |
| `CLOUDFLARE_ACCOUNT_ID` | For the chatbot | The Cloudflare account ID. Without it and the token, only the chatbot is off. |
| `CLOUDFLARE_API_TOKEN` | For the chatbot | A Cloudflare API token that may use Workers AI. Secret. |
| `AI_MODEL` | No | The Workers AI model. `@cf/meta/llama-3.3-70b-instruct-fp8-fast` if left out. |
| `CHAT_DAILY_LIMIT` | No | Chatbot requests for each student in one day. 5 if left out; 1 to 100. |
| `CHAT_SYSTEM_DAILY_LIMIT` | No | AI calls for everyone together in one day. 50 if left out; 1 to 10000. |
| `CHAT_PER_MINUTE` | No | Chatbot messages one student may send in a minute. 3 if left out; 1 to 60. |
| `REQUESTS_PER_MINUTE` | No | Requests one signed-in account may send in a minute. 120 if left out; 1 to 10000. |

Real environment variables win over `.env`. The app does not start if a needed setting is missing or wrong. Never commit `.env`.

## Database
Install PostgreSQL 17, the same major version as the Supabase project. Create the two databases once. Each command asks for your local `postgres` password.

```powershell
& "C:\Program Files\PostgreSQL\17\bin\createdb.exe" -h localhost -U postgres silid_aklatan_dev
```

```powershell
& "C:\Program Files\PostgreSQL\17\bin\createdb.exe" -h localhost -U postgres silid_aklatan_test
```

Then put your local password in `DATABASE_URL` and `TEST_DATABASE_URL` in `.env`. Characters such as `@ : / # ? %` in a password must be URL-encoded.

## Migrations
Migrations are run by hand. The app never runs them when it starts. They change the database in `DATABASE_URL`, so check which one that is first.

Apply all migrations:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

Show the current version:

```powershell
.\.venv\Scripts\alembic.exe current
```

Undo the last migration, on a local database only:

```powershell
.\.venv\Scripts\alembic.exe downgrade -1
```

Make a new migration after changing a model. Import new model modules in `alembic/env.py` first, and read the new file before applying it:

```powershell
.\.venv\Scripts\alembic.exe revision --autogenerate -m "describe the change"
```

Every migration that makes a table must also turn on RLS for it. Autogenerate does not do this.

## Start the app

```powershell
.\.venv\Scripts\fastapi.exe dev app/main.py
```

Open http://127.0.0.1:8000/docs. Press `Ctrl+C` to stop the app. `fastapi dev` is for development only.

## Sign-in setup
These are set in the dashboards, not in this code.

| Place | Setting |
|---|---|
| Supabase, JWT signing keys | Asymmetric keys. `<SUPABASE_URL>/auth/v1/.well-known/jwks.json` must list at least one key. |
| Google Cloud, OAuth web client | Authorized redirect URI: `<SUPABASE_URL>/auth/v1/callback`. The consent screen is Internal. |
| Supabase, Google provider | Enabled, with the client ID and client secret |
| Supabase, Auth Hooks, Before User Created | `public.hook_restrict_signup_to_dnsc` |
| Supabase, URL Configuration | Site URL `http://localhost:3000`, redirect URL `http://localhost:3000/**`. Add the live frontend address when it exists. |

To test sign-in without a frontend, start the app, then open this in a browser:

```
<SUPABASE_URL>/auth/v1/authorize?provider=google&redirect_to=http://localhost:3000
```

After sign-in, the address bar holds `access_token=...`. Copy only that value, up to the next `&`. At http://127.0.0.1:8000/docs, click **Authorize**, paste it, and run `GET /auth/me`. The rest of that address also holds secrets, so never paste it into a chat, an issue, or a screenshot.

## Deployment
The backend runs on a Render free web service, with its database on Supabase. Render deploys the `main` branch, so release by merging `dev` into `main` with a pull request. Python's version comes from `.python-version`.

### Render settings
| Setting | Value |
|---|---|
| Branch | `main` |
| Root directory | Leave empty |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Health check path | `/health` |
| Instance type | Free |

Add `ALLOWED_ORIGINS`, `DATABASE_URL`, and `SUPABASE_URL` as environment variables in the Render dashboard. Add a new setting there before releasing code that needs it, or the app will not start. Never save the real values in Git.

### Supabase address
In Supabase, open **Connect** and copy the **session pooler** address (port `5432`). Do not use the direct connection. Then:

1. Change `postgresql://` to `postgresql+psycopg://`.
2. Replace the password placeholder with the database password. URL-encode characters such as `@ : / # ? %`.
3. Add `?sslmode=require` at the end. This encrypts the connection. It does not verify the server's identity.

### Migrations on Supabase
Run them by hand, after review and approval, before releasing code that needs them. Give the address to one terminal only. `Read-Host` keeps it out of the command history.

```powershell
$secure = Read-Host "Supabase database address" -AsSecureString
```

```powershell
$env:DATABASE_URL = [System.Net.NetworkCredential]::new('', $secure).Password
```

Check where it points. This prints no password:

```powershell
.\.venv\Scripts\python.exe -c "from app.database import engine; print(engine.url.host, engine.url.port)"
```

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

```powershell
.\.venv\Scripts\alembic.exe current
```

Always remove it afterwards:

```powershell
Remove-Item Env:DATABASE_URL; Remove-Variable secure
```

Never put the Supabase address in `TEST_DATABASE_URL`. Never undo a migration on Supabase to test it.

### Free plan limits
The server sleeps after 15 minutes without traffic and takes about a minute to wake. Open it a few minutes before a demo.

## API basics for the frontend
The full list of endpoints is on the `/docs` page.

| Check | Answer |
|---|---|
| `GET /health` | `200` when the server is running. It does not use the database. |
| `GET /health/db` | `200` when the database works, or `503` when it does not. |

Both are public and return only a status.

### Signed-in requests
The frontend signs the user in with Supabase (Google), then sends the access token in a header:

```
Authorization: Bearer <access_token>
```

`GET /auth/me` returns the caller's own `user_id` and `email`.

| Status | Meaning |
|---|---|
| `200` | The token is valid and the email ends in exactly `@dnsc.edu.ph`. |
| `401` | The token is missing, wrong, or expired. |
| `403` | The token is valid, but the email is not a `@dnsc.edu.ph` address. Subdomains are refused. |
| `503` | The backend could not get Supabase's public keys. Try again later. |

### Profiles and roles
Call `GET /me` after sign-in. The first call creates a `student` profile. It returns `user_id`, `email`, `name`, `role` (`student`, `librarian`, or `admin`), `student_id`, and `needs_student_id`.

`PUT /me/student-id` with `{"student_id": "2023-00123"}` saves a student's ID, one time only. It must be 4 to 20 digits or dashes.

| Status | Meaning |
|---|---|
| `200` | Done. |
| `403` | The account is not active, or this role is not allowed. |
| `409` | No profile yet, the ID is already saved or used by another account, or the email belongs to another profile. Read `detail`. |
| `422` | Wrong input. The answer does not repeat what was sent. |

`GET /auth/me` also refuses accounts that are not active.

Role changes and student ID fixes are done through the API (see Accounts). These are still done by hand in the Supabase SQL editor. Check the email before running one.

```sql
-- Make the first admin. That person must sign in and call GET /me first.
update public.profiles set role = 'admin' where email = 'name@dnsc.edu.ph';
-- Turn an account off.
update public.profiles set is_active = false where email = 'name@dnsc.edu.ph';
```

Changes made by hand are not saved in the change log.

### Catalog
Every active account with a profile can search and read books. Only librarians can change the catalog; students and admins get `403`. Staff (librarians and admins) see retired books. Students never see them, and asking for one by ID gives `404`.

| Method and path | Does | Success |
|---|---|---|
| `POST /books` with `title`, `author`, `subject` | Add a book | `201` |
| `GET /books?q=data&page=1&page_size=20` | Search and list books, by title. At most 100 a page. | `200` |
| `GET /books/{id}` | One book | `200` |
| `PATCH /books/{id}` with any of `title`, `author`, `subject` | Edit | `200` |
| `POST /books/{id}/retire` | Retire, and reject the book's `Requested` and `Ready for pickup` records. Repeating it changes nothing. | `200` |
| `POST /books/{id}/restore` | Bring back. Repeating it changes nothing. | `200` |

The list also takes these, all optional, and a book must match every one sent:

| Input | Meaning |
|---|---|
| `q` | Text found anywhere in the title or the author, ignoring capital letters. It is matched as one piece, up to 300 characters. |
| `subject` | One subject |
| `available_only` | `true` shows only books with a copy available |

A book has `id`, `title`, `author`, `subject`, `copies_total` (always 5), `copies_available` (`copies_total` minus the copies held by borrow records, or 0 when retired), `is_retired`, `ol_work_key`, and `cover_id`. The list returns `items`, `total`, `page`, and `page_size`.

Title and author are 1 to 300 characters, and extra spaces are removed. Two books cannot have the same title and author, ignoring capital letters, even if one is retired (`409`). Unknown fields are refused (`422`). An unknown book is `404`. There is no delete.

The allowed subjects are in `app/models/book.py` and on the `/docs` page.

### Borrowing
Only active students can use these. Staff get `403` and use the endpoints under Staff borrowing.

| Method and path | Does | Success |
|---|---|---|
| `POST /borrow-requests` with `book_id` | Request one book. A saved student ID is needed. | `201` |
| `POST /borrow-requests/{id}/cancel` | Cancel your own `Requested` or `Ready for pickup` record. Repeating it changes nothing. | `200` |
| `GET /me/borrowings?active=true&page=1&page_size=20` | Your own records, newest first. `active` keeps those holding a copy. | `200` |

A student holds at most 3 books, 1 copy of a title, and a title is held by at most `copies_total` students. `Requested`, `Ready for pickup`, and `Borrowed` records hold a copy. A request is checked and saved in one transaction that locks the student's row, then the book's row, so two requests at the same moment cannot pass a limit.

| Answer | `detail` |
|---|---|
| `409` | `Save your student ID first` |
| `404` | `Book not found` (unknown or retired) |
| `409` | `You already have this book` |
| `409` | `You can have at most 3 books at a time` |
| `409` | `No copy of this book is left` |
| `409` | `Return your overdue book first` |
| `404` | `Borrow record not found` (unknown, or another student's) |
| `409` | `This record cannot be cancelled` |

### Staff borrowing
Only active librarians, except `GET /borrow-requests`, which admins may also use. Students get `403` on all of them, and admins get `403` on the rest.

| Method and path | Does | Success |
|---|---|---|
| `GET /borrow-requests?status=Requested` | Records with one status (`Requested`, `Ready for pickup`, `Borrowed`, `Returned`, or `Expired`), oldest first. `Returned` is newest return first. | `200` |
| `POST /borrow-requests/{id}/ready` | Mark a `Requested` record ready for pickup | `200` |
| `POST /borrow-requests/{id}/reject` with `reason` | Reject a `Requested` or `Ready for pickup` record | `200` |
| `POST /borrow-requests/{id}/handover`, optional `due_date` | Give out a `Requested` or `Ready for pickup` record | `200` |
| `POST /borrow-requests/{id}/return` | Record that a `Borrowed` book came back. The copy is free again. A return cannot be undone. | `200` |
| `POST /students/find` with `student_id` | One student and the books they hold. A `POST`, so the ID stays out of web addresses. | `200` |
| `POST /walk-ins` with `student_id`, `book_id`, optional `due_date` | Give a book at the desk. A waiting request for that title is handed over instead. | `201` new, `200` handed over |

A due date is a day in the Philippines (UTC+8) and the book is due at the end of it. Left out, it is `BORROW_DAYS` days after handover. A chosen date may be from today to 30 days ahead.

A `Ready for pickup` record may be picked up until `pickup_until`, the end of the second day after it was marked ready (`PICKUP_DAYS`). After that it becomes `Expired` and the copy is free. No timed job is used: old pickups are saved as `Expired` when borrow records or books are next read or changed.

A `Borrowed` record is overdue after its due date (`is_overdue`). A student with an overdue book cannot request, borrow at a walk-in, or receive a handover until it is returned.

| Answer | `detail` |
|---|---|
| `404` | `Borrow record not found`, `No student with this student ID`, or `Book not found` |
| `409` | `Only a requested record can be marked ready` |
| `409` | `This record cannot be rejected` |
| `409` | `This record cannot be handed over` |
| `409` | `This account is not an active student` |
| `409` | `The student has an overdue book` |
| `409` | `The due date must be from today to 30 days from today` |
| `409` | `The student already has this book`, `The student already has 3 books`, or `No copy of this book is left` |

### Accounts
Each role has its own work. Librarians run the desk and the catalog. Admins manage accounts, and may only view the catalog and the borrow request list.

| Method and path | Who | Does | Success |
|---|---|---|---|
| `POST /accounts/search` with optional `q`, `page`, `page_size` | Librarians and admins | Accounts whose name, email, or student ID holds `q`, ignoring capital letters. Librarians see only students; admins see everyone. A `POST`, so a student ID stays out of web addresses. | `200` |
| `PUT /accounts/{user_id}/student-id` with `student_id`, `reason` | Librarians and admins | Fix a student's ID | `200` |
| `PUT /accounts/{user_id}/role` with `role`, `reason` | Admins | Give another account a new role. It works on that user's next request. | `200` |
| `GET /account-changes?page=1&page_size=20` | Admins | The change log, newest first | `200` |

An account has `user_id`, `email`, `name`, `role`, `student_id`, and `is_active`. A change has `id`, `account` and `changed_by` (each `user_id`, `name`, `email`), `field` (`role` or `student_id`), `old_value`, `new_value`, `reason`, and `changed_at`. A `reason` is 3 to 200 characters.

Each change and its row in `profile_changes` are saved in one transaction. The caller's row and the changed row are locked in the order of their IDs, and the caller's role is checked again after the lock, so two admins demoting each other at once leave one admin.

| Answer | `detail` |
|---|---|
| `404` | `Account not found` (unknown, or a staff account when a librarian asks) |
| `409` | `You cannot change your own role` |
| `409` | `The account already has this value` |
| `409` | `This student still has requested, ready, or borrowed books. Close them first.` |
| `409` | `Only a student account has a student ID` |
| `409` | `This student ID is already used by another account` |
| `403` | `Your own role changed. Please sign in again.` |

Demo accounts are made in Supabase under **Authentication**, as confirmed users with a password and a `@dnsc.edu.ph` address.

The backend checks the token with Supabase's public keys and does not ask Supabase about each request. A token therefore keeps working until it expires, even if the user was signed out or deleted.

### Rate limits
A signed-in account may send 120 requests a minute, to all endpoints together (`REQUESTS_PER_MINUTE`). After that the answer is `429` `Too many requests. Please wait a moment.`, with a `Retry-After` header in seconds.

The counts are kept in the server's memory, so they start again when it restarts, and each server process counts on its own. Calls without a valid token, and the health checks, are not counted. This slows down misuse by an account. It cannot stop a large network attack.

Errors use `{"detail": ...}`:

| Status | `detail` |
|---|---|
| Most errors, such as `404` | A text message |
| `422`, wrong input | A **list** of problems |
| `500`, unexpected error | Always `"Internal server error"` |

The logs for unexpected errors show the error type and where it happened, not its text.

### Chatbot
Only active students. Staff get `403`. A student ID is not needed.

| Method and path | Does | Success |
|---|---|---|
| `POST /chat/recommendations` with `message` (1 to 300 characters) | Recommend up to 3 catalog books | `200` |

The answer has `recommendations` (each with `book` and a `reason`), `message` (text to show when there is no book, otherwise empty), and `remaining_today`.

The backend removes emails and ID-like numbers from the message, finds up to 20 matching books with PostgreSQL full-text search (a word with a root of 4 or more letters also matches longer words, so "fish" finds "Fisheries"; exact matches come first), and sends the AI only the message and each book's number, title, author, and subject. Book details and copies come from the database. The `reason` is written by the AI and is not checked. No message or answer is saved. The page should tell students not to type personal details, because the removal will not catch everything.

Each student has 5 requests a day (`CHAT_DAILY_LIMIT`), starting again at midnight Philippine time, and may send 3 messages a minute (`CHAT_PER_MINUTE`). A search with no match, and a failed AI call, do not count toward the 5.

All students together share 50 AI calls a day (`CHAT_SYSTEM_DAILY_LIMIT`), starting again at 00:00 UTC (8:00 AM Philippine time), when Cloudflare's free amount does. Failed calls count here.

| Answer | `detail` |
|---|---|
| `422` | The message is empty or too long, or there are other fields |
| `429` | `You have used today's 5 chatbot requests` |
| `429` | `Too many chatbot messages. Please wait a moment.` |
| `503` | `The chatbot has reached today's limit for everyone. Use catalog search.` |
| `503` | `The chatbot is not available right now. Use catalog search.` |

## Book import
The fetch script asks Open Library for books and saves them to a data file. It does not touch a database. It sends at most 1 request a second, identifies itself with the app name only, and stops at the first error or refusal without saving.

A small trial, 3 books for each subject:

```powershell
.\.venv\Scripts\python.exe -m scripts.fetch_books --per-subject 3 --output data/books-trial.json
```

The full fetch, saved to `data/books.json`:

```powershell
.\.venv\Scripts\python.exe -m scripts.fetch_books
```

Titles come from the English edition. Story books are left out of every subject except English, and at most 3 authors are kept.

It does not overwrite an existing file unless you add `--replace`. Check the file by hand: some books may be in the wrong subject. Commit `data/books.json`, not the trial file. 
### Load the file into the database
The load script reads the data file and never calls Open Library. It uses the database in `DATABASE_URL`.

```powershell
.\.venv\Scripts\python.exe -m scripts.load_books --file data/books-trial.json
```

Without `--file`, it loads `data/books.json`. It only adds books: one whose work key, or title and author, is already saved is skipped, so running it twice adds nothing. One wrong record, or any database failure, means nothing is saved. A database that is not on your computer is refused unless you add `--allow-remote`; do that only after the file is checked and the load into Supabase is approved.

## Run the tests
Install the test packages once. This also installs the app's packages.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Database tests use `TEST_DATABASE_URL`. They erase and rebuild what is in that database, and they stop at once if it is not a local `_test` database. The other settings in tests are fixed values.

Then run the tests:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

`requirements.txt` is what the live server installs. Test packages go in `requirements-dev.txt`. GitHub runs the tests on every pull request to `dev` and `main`.

## Where code goes
Create a folder only when a phase needs it.

| Place | What goes there |
|---|---|
| `app/routers/` | API paths. They only receive requests and send answers. |
| `app/services/` | The rules of each feature, such as the borrow limits |
| `app/models/` | Database tables |
| `app/schemas/` | The shapes of requests and responses |
| `scripts/` | Scripts a developer runs by hand, such as the book import |
| `tests/` | Tests |
| `alembic/` | Database migrations |
