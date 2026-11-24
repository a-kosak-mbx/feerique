import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from zoneinfo import ZoneInfo

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row

from .models import SERVICE_DURATIONS, SERVICE_NAMES


APP_DIR = Path(__file__).resolve().parent
SCHEDULE_LOCK = 183452193


def connect(*, read_only=False):
    db = psycopg.connect(row_factory=dict_row, connect_timeout=5)
    if read_only:
        db.read_only = True
        db.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    return db


def initialize(seed_demo: bool) -> None:
    with connect() as db:
        lock_schedule(db)
        db.execute((APP_DIR / "schema.sql").read_text(encoding="utf-8"))
        if seed_demo:
            create_demo(db)


def lock_schedule(db) -> None:
    # Schedule changes and booking creation evaluate the same snapshot under this lock.
    db.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEDULE_LOCK,))


def require_row(row, detail="Ничего не найдено."):
    if row is None:
        raise HTTPException(404, detail)
    return row


def event_by_id(db, event_id):
    return require_row(
        db.execute("SELECT * FROM events WHERE id = %s", (event_id,)).fetchone(),
        "Мероприятие не найдено.",
    )


def public_event(db, public_key):
    return require_row(
        db.execute(
            "SELECT * FROM events WHERE public_key = %s AND published",
            (public_key,),
        ).fetchone(),
        "Запись по этой ссылке закрыта.",
    )


def service_details(db, event_id):
    services = db.execute("SELECT * FROM services WHERE event_id = %s", (event_id,)).fetchall()
    by_code = {row["code"]: row for row in services}
    return [
        {**by_code[code], "name": name} for code, name in SERVICE_NAMES.items() if code in by_code
    ]


def teams_for_event(db, event_id):
    teams = db.execute(
        """
        SELECT t.id, t.name, t.photos,
               COALESCE(json_agg(
                   json_build_object('id', m.id, 'name', m.name, 'role', m.role, 'photos', m.photos)
                   ORDER BY tm.position
               ) FILTER (WHERE m.id IS NOT NULL), '[]') AS members
        FROM teams t LEFT JOIN team_members tm ON t.id = tm.team_id
        LEFT JOIN masters m ON m.id = tm.master_id
        WHERE t.event_id = %s
        GROUP BY t.id ORDER BY t.id
        """,
        (event_id,),
    ).fetchall()
    for team in teams:
        team["display_name"] = team["name"] or " + ".join(m["name"] for m in team["members"])
        team["portfolio"] = team["photos"] or list(
            dict.fromkeys(photo for member in team["members"] for photo in member["photos"])
        )
    return teams


def public_schedule(db, event):
    event_id = event["id"]
    zone = ZoneInfo(event["timezone"])
    slots = db.execute(
        """
        SELECT s.id, s.team_id, s.service, s.starts_at, s.duration, s.version,
               b.id IS NULL AS available
        FROM slots s JOIN services svc ON svc.event_id = s.event_id AND svc.code = s.service
        LEFT JOIN bookings b ON b.slot_id = s.id AND b.cancelled_at IS NULL
        WHERE s.event_id = %s AND s.deleted_at IS NULL AND s.starts_at > now() AND svc.enabled
        ORDER BY s.starts_at, s.id
        """,
        (event_id,),
    ).fetchall()
    for slot in slots:
        local = slot.pop("starts_at").astimezone(zone)
        slot["date"] = local.date()
        slot["time"] = local.strftime("%H:%M")
    return {
        "services": [
            {key: row[key] for key in ("code", "name", "duration", "price")}
            for row in service_details(db, event_id) if row["enabled"]
        ],
        "teams": [
            {
                "id": team["id"], "display_name": team["display_name"], "portfolio": team["portfolio"],
                "members": [{"role": master["role"]} for master in team["members"]],
            }
            for team in teams_for_event(db, event_id)
        ],
        "slots": slots,
    }


def local_to_utc(local, zone):
    candidates = {
        local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        for fold in (0, 1)
    }
    matches = [
        instant for instant in candidates if instant.astimezone(zone).replace(tzinfo=None) == local
    ]
    if len(matches) != 1:
        raise HTTPException(422, "Это местное время неоднозначно или отсутствует из-за перевода часов.")
    return matches[0]


def ensure_slot_fits(db, team_id, starts_at, duration, exclude_slot=None):
    collision = db.execute(
        """
        SELECT e.title FROM slots s
        JOIN events e ON e.id = s.event_id
        JOIN team_members theirs ON theirs.team_id = s.team_id
        JOIN team_members ours ON ours.team_id = %(team_id)s AND ours.master_id = theirs.master_id
        WHERE s.deleted_at IS NULL AND (%(exclude)s::int IS NULL OR s.id <> %(exclude)s)
          AND s.starts_at < %(finish)s
          AND s.starts_at + make_interval(mins => s.duration) > %(start)s
        LIMIT 1
        """,
        {
            "team_id": team_id, "exclude": exclude_slot, "start": starts_at,
            "finish": starts_at + timedelta(minutes=duration),
        },
    ).fetchone()
    if collision:
        raise HTTPException(409, f"У мастера уже есть слот в это время ({collision['title']}).")


def insert_event(db, *, title, location, description, event_date, timezone, currency, published,
                 public_key=None, is_demo=False):
    return db.execute(
        """
        INSERT INTO events
            (public_key, title, location, description, event_date, timezone, currency, published, is_demo)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            public_key or token_urlsafe(18), title, location, description, event_date, timezone,
            currency, published, is_demo,
        ),
    ).fetchone()


def insert_team(db, event_id, name, master_ids, photos=None):
    team = db.execute(
        "INSERT INTO teams (event_id, name, photos) VALUES (%s, %s, %s) RETURNING id",
        (event_id, name, photos or []),
    ).fetchone()
    set_team_members(db, team["id"], master_ids)
    return team["id"]


def set_team_members(db, team_id, master_ids):
    existing = db.execute("SELECT id FROM masters WHERE id = ANY(%s)", (master_ids,)).fetchall()
    if len(existing) != len(master_ids):
        raise HTTPException(422, "Выбранный мастер не найден в базе.")
    db.execute("DELETE FROM team_members WHERE team_id = %s", (team_id,))
    for position, master_id in enumerate(master_ids):
        db.execute(
            "INSERT INTO team_members (team_id, master_id, position) VALUES (%s, %s, %s)",
            (team_id, master_id, position),
        )


def create_demo(db):
    key = "demo-muah"
    if db.execute("SELECT id FROM events WHERE public_key = %s", (key,)).fetchone():
        return
    zone_name = "Europe/Moscow"
    zone = ZoneInfo(zone_name)
    today = datetime.now(zone).date()
    date = today + timedelta(days=(5 - today.weekday() - 3) % 7 + 3)
    event = insert_event(
        db, title="MUAH", location="Москва", description="Посмотрите работы мастеров и выберите удобное время для своего образа.",
        event_date=date, timezone=zone_name, currency="EUR", published=True, public_key=key, is_demo=True,
    )
    event_id = event["id"]
    for code, duration in SERVICE_DURATIONS.items():
        db.execute(
            "INSERT INTO services (event_id, code, duration, price) VALUES (%s, %s, %s, %s)",
            (event_id, code, duration, {"full": 200, "makeup": 110, "hair": 90}[code]),
        )
    masters = []
    for name, role, photos in (
        ("Алина Морозова", "Визажист и стилист", ["soft-glam", "golden-hour", "glow"]),
        ("София Волкова", "Визажист", ["glow", "evening"]),
        ("Мария Орлова", "Стилист по волосам", ["evening", "golden-hour"]),
    ):
        master = db.execute(
            "INSERT INTO masters (name, role, photos) VALUES (%s, %s, %s) RETURNING id",
            (name, role, [f"/static/portfolio/{photo}.webp" for photo in photos]),
        ).fetchone()
        masters.append(master["id"])
    team_ids = [insert_team(db, event_id, "", masters[:1]), insert_team(db, event_id, "", masters[1:])]
    for shift in (0, 1, 3):
        day = date + timedelta(days=shift)
        for team_index, team_id in enumerate(team_ids):
            for hour, minute, code in (
                (10, 0, "full"), (11, 45, "full"), (13, 30, "makeup"),
                (14, 30, "hair"), (15, 30, "full"), (17, 15, "full"),
            ):
                local = datetime(day.year, day.month, day.day, hour, minute)
                local += timedelta(minutes=15 * team_index)
                db.execute(
                    "INSERT INTO slots (event_id, team_id, service, starts_at, duration) VALUES (%s, %s, %s, %s, %s)",
                    (event_id, team_id, code, local_to_utc(local, zone), SERVICE_DURATIONS[code]),
                )


def flag(name: str) -> bool:
    return os.getenv(name, "").lower() in {"1", "true", "yes"}
