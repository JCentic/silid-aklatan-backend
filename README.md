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

Add `ALLOWED_ORIGINS` and `DATABASE_URL` as environment variables in the Render dashboard. Never save the real values in Git.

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

Errors use `{"detail": ...}`:

| Status | `detail` |
|---|---|
| Most errors, such as `404` | A text message |
| `422`, wrong input | A **list** of problems |
| `500`, unexpected error | Always `"Internal server error"` |

The logs for unexpected errors show the error type and where it happened, not its text.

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
| `tests/` | Tests |
| `alembic/` | Database migrations |
