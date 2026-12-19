# @APP@

@THEME@. A Python standard-library server with a JSON API and SQLite, plus a small frontend.

## Start

    python app/server.py --port 8000 --db data.db

Options: `--rate-window SECONDS` and `--rate-max N` limit failed logins per address (default 5 per 60 s).

## Seed

    python app/seed.py --db data.db

Creates the users `@ADMIN@` (admin) and `@USER@` plus demo data. Running it twice changes nothing.

## Tests

    python -m unittest discover -s tests

## API

- GET /api/health
- POST /api/register
- POST /api/login
- POST /api/logout
- GET /api/me
- GET /api/@PS@ and POST /api/@PS@
- GET /api/@PS@/<id>, PUT /api/@PS@/<id>, DELETE /api/@PS@/<id>
- POST /api/@PS@/<id>/@CS@
- GET /api/@CS@ (filters: @P@_id, @ENUM@, @INT@_min, q, sort; paging: page, per_page)
- GET /api/@CS@/export.csv
- GET /api/@CS@/<id>, PUT /api/@CS@/<id>, DELETE /api/@CS@/<id>
- GET /api/admin/users
- PUT /api/admin/users/<id>, DELETE /api/admin/users/<id>

Errors are JSON: `{"error": "validation_failed", "fields": {...}}`, `unauthorized`, `forbidden`, `not_found`, `conflict`, `rate_limited`.
