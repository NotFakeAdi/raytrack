"""The admin dashboard: a FastAPI router and a React app that talks only to it.

The browser never reaches Postgres. It calls /admin/api, those routes call
services/, and services/ calls the same functions Telegram calls -- so a
[Watch] button and `/watch CA` cannot drift apart, because they are one
implementation.

Fail closed: with no ADMIN_API_TOKEN set, every route returns 503 and the
dashboard does not exist.
"""
