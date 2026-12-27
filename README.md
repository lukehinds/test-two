# To-do app

A small to-do web app: add a task, mark it done, delete it. Tasks are stored in
SQLite, so they survive a restart. It uses only the Python 3.12 standard
library (no pip install) and a plain HTML/CSS/JS page with no framework and no login.

## Start it

```sh
python3 app.py
```

Then open http://127.0.0.1:8000/ .

### Settings (environment variables)

| Variable  | Default     | Meaning                              |
|-----------|-------------|--------------------------------------|
| `HOST`    | `127.0.0.1` | Address to listen on                 |
| `PORT`    | `8000`      | Port to listen on                    |
| `TODO_DB` | `./todo.db` | Path of the SQLite database file     |

Example: `PORT=9000 TODO_DB=/tmp/tasks.db python3 app.py`

## Run the tests

```sh
python3 -m unittest discover -s tests -v
```

## API

All bodies are JSON. Errors look like `{"error": "message"}`.

| Method & path            | Body              | Success                     | Errors |
|--------------------------|-------------------|-----------------------------|--------|
| `GET /api/tasks`         | –                 | `200` list of tasks by id   | – |
| `POST /api/tasks`        | `{"title": str}`  | `201` the new task          | `400` empty/missing title or bad JSON |
| `PATCH /api/tasks/<id>`  | `{"done": bool}`  | `200` the updated task      | `400` non-boolean `done`, `404` unknown id |
| `DELETE /api/tasks/<id>` | –                 | `204` no body               | `404` unknown id |

A task looks like `{"id": 1, "title": "Buy milk", "done": false, "created_at": "2026-12-27T12:00:00+00:00"}`.

`GET /` serves the page and `GET /static/<file>` serves its assets.

## Files

- `app.py` – HTTP server, API and SQLite storage
- `static/` – the page (`index.html`, `app.js`, `style.css`)
- `tests/` – unittest suite
