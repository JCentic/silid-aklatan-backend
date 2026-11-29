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

Real environment variables win over `.env`. The app does not start if a needed setting is missing or wrong. Never commit `.env`. The tests use their own values.

## Start the app

```powershell
.\.venv\Scripts\fastapi.exe dev app/main.py
```

Open http://127.0.0.1:8000/docs. Press `Ctrl+C` to stop the app. `fastapi dev` is for development only.

## Run the tests
Install the test packages once. This also installs the app's packages.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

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
