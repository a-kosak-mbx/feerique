import os
from hashlib import sha256
from hmac import compare_digest, new as hmac
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, time

from fastapi import APIRouter, HTTPException, Request, Response

from .db import flag
from .models import LoginInput


COOKIE = "reservation_admin"
SESSION_SECONDS = 12 * 3600
router = APIRouter(prefix="/api/admin")
attempts = {}
attempts_lock = Lock()


def admin_password():
    return os.environ["ADMIN_PASSWORD"].encode("utf-8")


def sign(payload):
    return hmac(admin_password(), ("reservation-session:" + payload).encode(), sha256).hexdigest()


def has_session(request: Request):
    cookie = request.cookies.get(COOKIE, "")
    parts = cookie.split(".")
    if len(parts) != 3 or not parts[0].isdigit() or not cookie.isascii() or len(cookie) > 128:
        return False
    expires, nonce, signature = parts
    return int(expires) > time() and compare_digest(signature, sign(f"{expires}.{nonce}"))


def check_action(request: Request):
    if request.headers.get("X-Admin-Action") != "1":
        raise HTTPException(403, "Запрос к панели не разрешён.")


def require_admin(request: Request):
    if not has_session(request):
        raise HTTPException(401, "Войдите в панель организатора.")
    if request.method not in {"GET", "HEAD"}:
        check_action(request)


@router.post("/login")
def login(data: LoginInput, request: Request, response: Response):
    check_action(request)
    client = request.client.host if request.client else ""
    now = monotonic()
    with attempts_lock:
        for key in [key for key, (deadline, _) in attempts.items() if deadline <= now]:
            del attempts[key]
        deadline, count = attempts.get(client, (now + 300, 0))
        if count >= 10:
            raise HTTPException(429, "Слишком много попыток. Попробуйте через несколько минут.")
        if not compare_digest(data.password.encode("utf-8"), admin_password()):
            attempts[client] = (deadline, count + 1)
            raise HTTPException(401, "Неверный пароль.")
        attempts.pop(client, None)
    payload = f"{int(time()) + SESSION_SECONDS}.{token_urlsafe(18)}"
    response.set_cookie(
        COOKIE, f"{payload}.{sign(payload)}", max_age=SESSION_SECONDS, httponly=True,
        secure=flag("SECURE_COOKIE"), samesite="lax", path="/",
    )
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response):
    check_action(request)
    response.delete_cookie(COOKIE, path="/", secure=flag("SECURE_COOKIE"), httponly=True, samesite="lax")
    return {"ok": True}
