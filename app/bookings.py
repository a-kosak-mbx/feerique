from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .db import lock_schedule, public_event
from .models import SERVICE_NAMES


def receipt(booking):
    local = booking["starts_at"].astimezone(ZoneInfo(booking["timezone"]))
    return {
        "id": booking["id"],
        "first_name": booking["first_name"],
        "last_name": booking["last_name"],
        "team": booking["team"],
        "service": SERVICE_NAMES[booking["service"]],
        "date": local.date(),
        "time": local.strftime("%H:%M"),
        "duration": booking["duration"],
    }


def create_booking(db, data, *, event_id=None, public_key=None, notify=False):
    lock_schedule(db)
    if public_key is not None:
        event_id = public_event(db, public_key)["id"]
    slot = db.execute(
        """
        SELECT s.starts_at, s.duration, s.service, s.version, s.starts_at > clock_timestamp() AS future,
               s.deleted_at IS NULL AND svc.enabled AS bookable, e.title, e.timezone, e.is_demo,
               COALESCE(NULLIF(t.name, ''), (
                   SELECT string_agg(m.name, ' + ' ORDER BY tm.position)
                   FROM team_members tm JOIN masters m ON m.id = tm.master_id WHERE tm.team_id = t.id
               )) AS team
        FROM slots s JOIN events e ON e.id = s.event_id JOIN teams t ON t.id = s.team_id
        JOIN services svc ON svc.event_id = s.event_id AND svc.code = s.service
        WHERE s.id = %s AND s.event_id = %s
        """,
        (data.slot_id, event_id),
    ).fetchone()
    if slot is None:
        raise HTTPException(409, "Этот слот больше не доступен.")
    existing = db.execute(
        "SELECT * FROM bookings WHERE request_key = %s", (data.request_key,)
    ).fetchone()
    if existing:
        if (existing["cancelled_at"] is None and existing["slot_id"] == data.slot_id
                and existing["first_name"] == data.first_name and existing["last_name"] == data.last_name):
            return receipt({**slot, **existing})
        raise HTTPException(409, "Эту попытку записи уже обработали. Выберите время ещё раз.")
    if not slot["bookable"] or not slot["future"] or slot["version"] != data.slot_version:
        raise HTTPException(409, "Время или условия записи изменились. Выберите актуальный слот.")
    booking = db.execute(
        """
        INSERT INTO bookings (slot_id, first_name, last_name, request_key) VALUES (%s, %s, %s, %s)
        ON CONFLICT (slot_id) WHERE cancelled_at IS NULL DO NOTHING RETURNING *
        """,
        (data.slot_id, data.first_name, data.last_name, data.request_key),
    ).fetchone()
    if booking is None:
        raise HTTPException(409, "Это время уже заняли. Выберите другой слот.")
    result = receipt({**slot, **booking})
    if notify and not slot["is_demo"]:
        day = result["date"].strftime("%d.%m.%Y")
        message = (
            f"Новая запись · {slot['title']}\n"
            f"{data.first_name} {data.last_name}\n"
            f"{result['service']} · {result['team']}\n"
            f"{day}, {result['time']} ({slot['timezone']})"
        )
        db.execute("INSERT INTO telegram_outbox (body) VALUES (%s)", (message,))
    return result
