import asyncio
import os
from contextlib import asynccontextmanager, suppress
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import admin, auth, telegram
from .bookings import create_booking
from .db import APP_DIR, connect, event_by_id, flag, initialize, public_event, public_schedule
from .models import BookingInput


@asynccontextmanager
async def lifespan(app):
    if len(os.getenv("ADMIN_PASSWORD", "")) < 12:
        raise RuntimeError("Set ADMIN_PASSWORD to at least 12 characters.")
    admin.media_dir().mkdir(exist_ok=True, parents=True)
    await asyncio.to_thread(initialize, flag("SEED_DEMO"))
    job = asyncio.create_task(telegram.run_worker()) if telegram.enabled() else None
    try:
        yield
    finally:
        if job:
            job.cancel()
            with suppress(asyncio.CancelledError):
                await job


app = FastAPI(title="Запись к мастерам", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(auth.router)
app.include_router(admin.router)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")


@app.middleware("http")
async def page_headers(request, call_next):
    length = request.headers.get("content-length", "")
    path = request.url.path
    if request.method in {"POST", "PUT", "DELETE"} and length.isdigit() and len(length) < 20:
        limit = admin.photo_limit + 64 * 1024 if path.startswith("/api/admin/photos/") else 64 * 1024
        if int(length) > limit:
            return JSONResponse({"detail": "Размер запроса превышает ограничение."}, status_code=413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    if not path.startswith(("/static/", "/media/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    messages = [
        error["msg"].removeprefix("Value error, ")
        for error in exc.errors() if error["type"] == "value_error"
    ]
    return JSONResponse(
        {"detail": messages[0] if messages else "Проверьте заполнение полей."}, status_code=422
    )


def guest_page(request, event, schedule, *, preview=False):
    return templates.TemplateResponse(
        request=request,
        name="guest.html",
        context={
            "event": event,
            "data": jsonable_encoder({
                **schedule, "key": event["public_key"], "date": event["event_date"],
                "currency": event["currency"], "preview": preview,
            }),
            "preview": preview,
        },
    )


def unavailable(request, *, status_code=200):
    return templates.TemplateResponse(
        request=request, name="unavailable.html", context={}, status_code=status_code
    )


@app.get("/healthz")
def health():
    with connect() as db:
        db.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/robots.txt")
def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


@app.get("/")
def home(request: Request):
    if not flag("SEED_DEMO"):
        return unavailable(request)
    return show_event(request, "demo-muah")


@app.get("/e/{key}")
def show_event(request: Request, key: str):
    with connect(read_only=True) as db:
        try:
            event = public_event(db, key)
        except HTTPException as error:
            return unavailable(request, status_code=error.status_code)
        return guest_page(request, event, public_schedule(db, event))


@app.get("/api/events/{key}/schedule")
def schedule(key: str):
    with connect(read_only=True) as db:
        return public_schedule(db, public_event(db, key))


@app.post("/api/events/{key}/bookings", status_code=201)
def book(key: str, data: BookingInput):
    with connect() as db:
        return create_booking(db, data, public_key=key, notify=telegram.enabled())


@app.get("/admin")
def admin_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="admin.html",
        context={"signed_in": auth.has_session(request), "telegram_enabled": telegram.enabled()},
    )


@app.get("/admin/preview/{event_id}", dependencies=[Depends(auth.require_admin)])
def preview_event(request: Request, event_id: int):
    with connect(read_only=True) as db:
        event = event_by_id(db, event_id)
        return guest_page(request, event, public_schedule(db, event), preview=True)


@app.get("/media/{name}")
def media(name: Annotated[str, Path(pattern=r"^[0-9a-f]{32}\.webp$")]):
    path = admin.media_dir() / name
    if not path.is_file():
        raise HTTPException(404, "Фото не найдено.")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=3600"})
