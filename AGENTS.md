# Quickyee Backend — Rules (keep short; read code for examples)

## Layout
`app/modules/<module>/{domain,infrastructure,application}` (DDD / Clean Architecture)
- domain: entities (`@dataclass(slots=True)`), enums, exceptions, repository Protocol, dto. No FastAPI/SQLAlchemy.
- infrastructure: SQLAlchemy 2.0 models, repository impl, mapper.
- application: command.py (`@dataclass(slots=True, kw_only=True)`), dto.py, handler.py (`__slots__`).
- Presentation: `app/api/v1/` (routers, schemas). Depends only on application + Pydantic.
- Look at an existing module (e.g. `app/modules/collections/mcc_collection`) as the template.

## Rules
- Time: never `datetime.now()/utcnow()`. Use `app.core.clock`: `now_naive_ist()` for DB, `to_naive_ist()` for input, `now_ist()` only if tz-aware needed.
- DI: register repo in `app/modules/configurator.py::_repo_config`, handler in `_handler_config` (classmethod), accessor in `app/modules/dependencies.py`. Never instantiate in routers.
- Responses: list → `status, code, message, items, limit, offset, total, pages, next_page, has_more` (use `_compute_pagination`). Single → `status, code, message, data`. Use ORJSONResponse for heavy endpoints.
- Models: inherit `Base`, `UUIDMixin`, `AuditMixin`/`TimestampMixin`, `SoftDeleteMixin` if soft-deletable. Use `Mapped[...]`. Writes inside `async with database.transaction()`.
- Auth: `request.state.user` (`CurrentUser`), roles via `Role` enum. Public routes go in `app/middleware/authentication.py` and `app/bootstrap/middleware.py`.
- Python 3.13: `T | None`, `list[T]`; no `typing.Union/List/Optional`. Partial update: `model_dump(exclude_unset=True, exclude_none=True)`. Keep existing docstrings.
- Web admin pages: qt- theme (`theme.css`, `macros/ui.html`), calm blue look.
- Git: no commit/push unless asked. Format `type(scope): #issue message`, branch from develop.

## Token hygiene
- Don't read `app/web/static/vendor|images`, `theme.css`, baseline migration, `.venv`. Grep first, read with offset/limit.
