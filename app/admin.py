import os
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import xlsxwriter
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.responses import Response

from . import telegram
from .auth import require_admin
from .bookings import create_booking
from .db import (
    connect, ensure_slot_fits, event_by_id, insert_event, insert_team, local_to_utc,
    lock_schedule, require_row, service_details, set_team_members, teams_for_event,
)
from .models import BookingInput, EventCopy, EventInput, MasterInput, PhotoInput, SERVICE_NAMES, SlotInput, TeamInput


router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])
photo_limit = 12 * 1024 * 1024


def media_dir():
    return Path(os.getenv("MEDIA_DIR", "data/media")).resolve()


def write_services(db, event_id, services):
    for service in services:
        db.execute(
            """
            INSERT INTO services (event_id, code, duration, price, enabled) VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (event_id, code) DO UPDATE SET
                duration = excluded.duration, price = excluded.price, enabled = excluded.enabled
            """,
            (event_id, service.code, service.duration, service.price, service.enabled),
        )


@router.get("/events")
def events():
    with connect() as db:
        return db.execute("SELECT * FROM events ORDER BY event_date DESC, id DESC").fetchall()


@router.post("/events", status_code=201)
def add_event(data: EventInput):
    with connect() as db:
        event = insert_event(db, **data.model_dump(exclude={"services"}))
        write_services(db, event["id"], data.services)
        return event


def schedule_rows(db, event):
    slots = db.execute(
        """
        SELECT s.id, s.team_id, s.service, s.starts_at, s.duration, s.version,
               svc.enabled, b.id AS booking_id, b.first_name, b.last_name, b.created_at
        FROM slots s JOIN services svc ON s.event_id = svc.event_id AND s.service = svc.code
        LEFT JOIN bookings b ON b.slot_id = s.id AND b.cancelled_at IS NULL
        WHERE s.event_id = %s AND s.deleted_at IS NULL
        ORDER BY s.starts_at, s.id
        """,
        (event["id"],),
    ).fetchall()
    zone = ZoneInfo(event["timezone"])
    for slot in slots:
        slot["local_start"] = slot["starts_at"].astimezone(zone).strftime("%Y-%m-%dT%H:%M")
        slot["future"] = slot.pop("starts_at") > datetime.now(UTC)
    return slots


@router.get("/events/{event_id}")
def event_detail(event_id: int):
    with connect(read_only=True) as db:
        event = event_by_id(db, event_id)
        return {
            "event": event,
            "services": service_details(db, event_id),
            "teams": teams_for_event(db, event_id),
            "slots": schedule_rows(db, event),
        }


@router.put("/events/{event_id}")
def update_event(event_id: int, data: EventInput):
    with connect() as db:
        lock_schedule(db)
        previous = event_by_id(db, event_id)
        if previous["timezone"] != data.timezone and db.execute(
            "SELECT 1 FROM slots WHERE event_id = %s AND deleted_at IS NULL LIMIT 1", (event_id,)
        ).fetchone():
            raise HTTPException(409, "У мероприятия с расписанием часовой пояс уже зафиксирован.")
        current_services = {row["code"]: row for row in service_details(db, event_id)}
        changed = [service.code for service in data.services if (
            service.price != current_services[service.code]["price"]
            or service.enabled != current_services[service.code]["enabled"]
            or previous["currency"] != data.currency
        )]
        if changed:
            db.execute(
                "UPDATE slots SET version = version + 1 WHERE event_id = %s AND service = ANY(%s)",
                (event_id, changed),
            )
        event = db.execute(
            """
            UPDATE events SET title = %(title)s, location = %(location)s,
                description = %(description)s, event_date = %(event_date)s,
                timezone = %(timezone)s, currency = %(currency)s, published = %(published)s
            WHERE id = %(id)s RETURNING *
            """,
            {**data.model_dump(exclude={"services"}), "id": event_id},
        ).fetchone()
        write_services(db, event_id, data.services)
        return event


@router.post("/events/{event_id}/copy", status_code=201)
def copy_event(event_id: int, data: EventCopy):
    with connect() as db:
        lock_schedule(db)
        source = event_by_id(db, event_id)
        target = insert_event(
            db, title=data.title, location=source["location"], description=source["description"],
            event_date=data.event_date, timezone=source["timezone"], currency=source["currency"],
            published=False,
        )
        db.execute(
            """
            INSERT INTO services (event_id, code, duration, price, enabled)
            SELECT %s, code, duration, price, enabled FROM services WHERE event_id = %s
            """,
            (target["id"], event_id),
        )
        shift = data.event_date - source["event_date"]
        timezone = ZoneInfo(source["timezone"])
        for team in teams_for_event(db, event_id):
            new_id = insert_team(
                db, target["id"], team["name"], [m["id"] for m in team["members"]], team["photos"]
            )
            slots = db.execute(
                "SELECT * FROM slots WHERE team_id = %s AND deleted_at IS NULL ORDER BY starts_at",
                (team["id"],),
            ).fetchall()
            for slot in slots:
                local = slot["starts_at"].astimezone(timezone).replace(tzinfo=None) + shift
                start = local_to_utc(local, timezone)
                ensure_slot_fits(db, new_id, start, slot["duration"])
                db.execute(
                    "INSERT INTO slots (event_id, team_id, service, starts_at, duration) VALUES (%s, %s, %s, %s, %s)",
                    (target["id"], new_id, slot["service"], start, slot["duration"]),
                )
        return target


@router.get("/masters")
def masters():
    with connect() as db:
        return db.execute("SELECT * FROM masters ORDER BY name, id").fetchall()


@router.post("/masters", status_code=201)
def add_master(data: MasterInput):
    with connect() as db:
        return db.execute(
            "INSERT INTO masters (name, role) VALUES (%s, %s) RETURNING *", (data.name, data.role)
        ).fetchone()


@router.put("/masters/{master_id}")
def edit_master(master_id: int, data: MasterInput):
    with connect() as db:
        return require_row(
            db.execute(
                "UPDATE masters SET name = %s, role = %s WHERE id = %s RETURNING *",
                (data.name, data.role, master_id),
            ).fetchone(),
            "Мастер не найден.",
        )


@router.post("/events/{event_id}/teams", status_code=201)
def add_team(event_id: int, data: TeamInput):
    with connect() as db:
        lock_schedule(db)
        event_by_id(db, event_id)
        return {"id": insert_team(db, event_id, data.name, data.master_ids)}


def team_has_bookings(db, team_id):
    return db.execute(
        "SELECT 1 FROM bookings b JOIN slots s ON s.id = b.slot_id WHERE s.team_id = %s LIMIT 1",
        (team_id,),
    ).fetchone() is not None


@router.put("/teams/{team_id}")
def edit_team(team_id: int, data: TeamInput):
    with connect() as db:
        lock_schedule(db)
        require_row(db.execute("SELECT id FROM teams WHERE id = %s", (team_id,)).fetchone())
        rows = db.execute(
            "SELECT master_id FROM team_members WHERE team_id = %s ORDER BY position", (team_id,)
        ).fetchall()
        if data.master_ids != [row["master_id"] for row in rows]:
            if team_has_bookings(db, team_id):
                raise HTTPException(409, "Состав можно менять до появления записей у этой команды.")
            set_team_members(db, team_id, data.master_ids)
            slots = db.execute(
                "SELECT * FROM slots WHERE team_id = %s AND deleted_at IS NULL", (team_id,)
            ).fetchall()
            for slot in slots:
                ensure_slot_fits(db, team_id, slot["starts_at"], slot["duration"], slot["id"])
            db.execute("UPDATE slots SET version = version + 1 WHERE team_id = %s", (team_id,))
        db.execute("UPDATE teams SET name = %s WHERE id = %s", (data.name, team_id))
        return {"id": team_id}


@router.delete("/teams/{team_id}")
def remove_team(team_id: int):
    with connect() as db:
        lock_schedule(db)
        if team_has_bookings(db, team_id):
            raise HTTPException(409, "У команды есть история записей. Её нельзя удалить.")
        team = require_row(db.execute(
            "DELETE FROM teams WHERE id = %s RETURNING photos", (team_id,)
        ).fetchone())
    for photo in team["photos"]:
        remove_unreferenced_photo(photo)
    return {"ok": True}


def media_table(scope):
    return {"master": "masters", "team": "teams"}[scope]


def remove_unreferenced_photo(url):
    if not url.startswith("/media/"):
        return
    with connect() as db:
        referenced = db.execute(
            """
            SELECT EXISTS (SELECT 1 FROM masters WHERE %s = ANY(photos)) OR
                   EXISTS (SELECT 1 FROM teams WHERE %s = ANY(photos)) AS used
            """,
            (url, url),
        ).fetchone()
    if not referenced["used"]:
        (media_dir() / Path(url).name).unlink(missing_ok=True)


@router.post("/photos/{scope}/{owner_id}", status_code=201)
def upload_photo(scope: str, owner_id: int, file: UploadFile):
    if scope not in {"master", "team"}:
        raise HTTPException(404, "Портфолио не найдено.")
    payload = file.file.read(photo_limit + 1)
    if len(payload) > photo_limit:
        raise HTTPException(413, "Размер фото должен быть до 12 МБ.")
    try:
        with Image.open(BytesIO(payload), formats=["JPEG", "PNG", "WEBP"]) as source:
            if source.width * source.height > 32_000_000:
                raise HTTPException(413, "Разрешение фото должно быть до 32 мегапикселей.")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1600, 1600))
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        raise HTTPException(422, "Загрузите исправное изображение JPEG, PNG или WebP.") from None
    name = f"{uuid4().hex}.webp"
    path = media_dir() / name
    url = f"/media/{name}"
    try:
        image.save(path, "WEBP", quality=87, method=5)
        with connect() as db:
            table = media_table(scope)
            owner = require_row(
                db.execute(f"SELECT photos FROM {table} WHERE id = %s FOR UPDATE", (owner_id,)).fetchone()
            )
            if len(owner["photos"]) >= 20:
                raise HTTPException(422, "В одно портфолио можно загрузить до 20 фото.")
            db.execute(f"UPDATE {table} SET photos = array_append(photos, %s) WHERE id = %s", (url, owner_id))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"url": url}


@router.delete("/photos/{scope}/{owner_id}")
def remove_photo(scope: str, owner_id: int, data: PhotoInput):
    if scope not in {"master", "team"}:
        raise HTTPException(404, "Портфолио не найдено.")
    table = media_table(scope)
    with connect() as db:
        lock_schedule(db)
        row = db.execute(
            f"UPDATE {table} SET photos = array_remove(photos, %s) WHERE id = %s AND %s = ANY(photos) RETURNING id",
            (data.url, owner_id, data.url),
        ).fetchone()
        require_row(row, "Фото не найдено.")
    remove_unreferenced_photo(data.url)
    return {"ok": True}


def slot_time(db, event, data, exclude_slot=None):
    team = db.execute(
        "SELECT id FROM teams WHERE id = %s AND event_id = %s", (data.team_id, event["id"])
    ).fetchone()
    require_row(team, "Команда не найдена в этом мероприятии.")
    starts_at = local_to_utc(data.local_start, ZoneInfo(event["timezone"]))
    if starts_at <= datetime.now(UTC):
        raise HTTPException(422, "Укажите будущее время.")
    ensure_slot_fits(db, data.team_id, starts_at, data.duration, exclude_slot)
    return starts_at


@router.post("/events/{event_id}/slots", status_code=201)
def add_slot(event_id: int, data: SlotInput):
    with connect() as db:
        lock_schedule(db)
        event = event_by_id(db, event_id)
        start = slot_time(db, event, data)
        return db.execute(
            """
            INSERT INTO slots (event_id, team_id, service, starts_at, duration)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
            """,
            (event_id, data.team_id, data.service, start, data.duration),
        ).fetchone()


def editable_slot(db, slot_id):
    slot = require_row(db.execute(
        "SELECT * FROM slots WHERE id = %s AND deleted_at IS NULL", (slot_id,)
    ).fetchone(), "Слот не найден.")
    if db.execute(
        "SELECT id FROM bookings WHERE slot_id = %s AND cancelled_at IS NULL", (slot_id,)
    ).fetchone():
        raise HTTPException(409, "Сначала отмените запись гостя на этот слот.")
    return slot


@router.put("/slots/{slot_id}")
def edit_slot(slot_id: int, data: SlotInput):
    with connect() as db:
        lock_schedule(db)
        slot = editable_slot(db, slot_id)
        event = event_by_id(db, slot["event_id"])
        start = slot_time(db, event, data, slot_id)
        db.execute(
            """
            UPDATE slots SET team_id = %s, service = %s, duration = %s, starts_at = %s,
                version = version + 1 WHERE id = %s
            """,
            (data.team_id, data.service, data.duration, start, slot_id),
        )
        return {"id": slot_id}


@router.delete("/slots/{slot_id}")
def remove_slot(slot_id: int):
    with connect() as db:
        lock_schedule(db)
        editable_slot(db, slot_id)
        db.execute("UPDATE slots SET deleted_at = now() WHERE id = %s", (slot_id,))
        return {"ok": True}


@router.post("/events/{event_id}/bookings", status_code=201)
def add_guest(event_id: int, data: BookingInput):
    with connect() as db:
        return create_booking(db, data, event_id=event_id, notify=telegram.enabled())


@router.delete("/bookings/{booking_id}")
def cancel_booking(booking_id: int):
    with connect() as db:
        lock_schedule(db)
        require_row(db.execute(
            "UPDATE bookings SET cancelled_at = COALESCE(cancelled_at, now()) WHERE id = %s RETURNING id",
            (booking_id,),
        ).fetchone(), "Запись не найдена.")
        return {"ok": True}


@router.get("/events/{event_id}/bookings.xlsx")
def export_bookings(event_id: int):
    with connect(read_only=True) as db:
        event = event_by_id(db, event_id)
        slots = schedule_rows(db, event)
        teams = {team["id"]: team["display_name"] for team in teams_for_event(db, event_id)}
    output = BytesIO()
    with xlsxwriter.Workbook(output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}) as book:
        sheet = book.add_worksheet("Записи")
        header = book.add_format({"bold": True, "bg_color": "#262323", "font_color": "#FFFFFF"})
        date_format = book.add_format({"num_format": "dd.mm.yyyy"})
        time_format = book.add_format({"num_format": "hh:mm"})
        sheet.write_row(0, 0, ["Дата", "Время", "Мастер / команда", "Услуга", "Имя", "Фамилия", "Минуты"], header)
        for index, slot in enumerate((row for row in slots if row["booking_id"]), 1):
            start = datetime.fromisoformat(slot["local_start"])
            sheet.write_datetime(index, 0, start.date(), date_format)
            sheet.write_datetime(index, 1, start.time(), time_format)
            sheet.write_row(index, 2, [
                teams[slot["team_id"]], SERVICE_NAMES[slot["service"]], slot["first_name"],
                slot["last_name"], slot["duration"],
            ])
        sheet.set_column(0, 1, 14)
        sheet.set_column(2, 3, 30)
        sheet.set_column(4, 5, 24)
        sheet.set_column(6, 6, 12)
        sheet.freeze_panes(1, 0)
        sheet.autofilter(0, 0, max(sheet.dim_rowmax, 1), 6)
    return Response(
        output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="bookings-{event_id}.xlsx"'},
    )
