import json
import re
import secrets
from urllib.parse import urlsplit

from markupsafe import Markup
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

from . import db as dbm
from . import passkeys as pk
from .activity import record
from .core import (
    APP_PATH, LOGIN_IP, LOGIN_USER, ROLES, auth, client_ip, create_session, csrf_form, csrf_header, public_rate_limit, templates,
    cookie_name, cookie_secure, get_session, log, public_base, read_form, render, safe_log, set_session_cookie,
)
from .qr import qr_svg
from .security import (
    hash_pw, needs_rehash, new_token, new_totp_secret, password_problem, token_hash, totp_uri, verify_pw,
    verify_totp,
)

USERNAME_RE = re.compile(r"[A-Za-z0-9_.-]{3,32}")


# ======================================================================= login / logout
def _safe_next(raw) -> str | None:
    """Bara apparnas egna sökvägar (/tm, /plan …) – ingen öppen redirect."""
    raw = str(raw or "")
    return raw if APP_PATH.fullmatch(raw) else None


async def login(request: Request):
    if request.method == "GET":
        nxt = _safe_next(request.query_params.get("next"))
        if get_session(request):
            return RedirectResponse(nxt or "/", 303)
        return render(request, "login.html", insecure=request.url.scheme != "https", next=nxt)

    form = await read_form(request)
    username = str(form.get("username", ""))[:64].strip()
    password = str(form.get("password", ""))[:256]
    code = str(form.get("code", ""))[:12]
    ip, ukey = client_ip(request), "u:" + username.lower()

    if LOGIN_IP.blocked(ip) or LOGIN_USER.blocked(ukey):
        log.warning("login_blocked ip=%s user=%s", ip, safe_log(username))
        return render(request, "login.html", error="För många misslyckade försök. Vänta 15 minuter.", status=429,
                      next=_safe_next(form.get("next")))

    with dbm.db() as c:
        u = c.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        ok = verify_pw(u["pw_hash"] if u else None, password)
        if ok and u["totp_secret"]:
            step = verify_totp(u["totp_secret"], code, u["totp_last_step"])
            ok = step is not None
            if ok:
                c.execute("UPDATE users SET totp_last_step = ? WHERE id = ?", (step, u["id"]))
        if not ok:
            LOGIN_IP.hit(ip)
            LOGIN_USER.hit(ukey)
            log.warning("login_failed ip=%s user=%s", ip, safe_log(username))
            record("login_failed", f"Lösenord · {ip}", username=safe_log(username))
            return render(request, "login.html", error="Fel användarnamn, lösenord eller kod.", status=401,
                          next=_safe_next(form.get("next")))

        if needs_rehash(u["pw_hash"]):
            c.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (hash_pw(password), u["id"]))
        old = request.cookies.get(cookie_name(request))
        if old:  # förhindra session fixation
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(old),))
        token = create_session(c, u["id"])

    LOGIN_USER.reset(ukey)
    log.info("login_ok ip=%s user=%s", ip, safe_log(username))
    record("login", f"Lösenord · {ip}", username=u["username"])
    resp = RedirectResponse("/account" if u["must_change_pw"] else (_safe_next(form.get("next")) or "/"), 303)
    set_session_cookie(resp, token, request)
    return resp


# ======================================================================= passkeys
def _rp(request: Request) -> tuple[str, str]:
    """(origin, RP-id) – sajtens adress och värdnamn, som webbläsaren binder nyckeln till."""
    origin = public_base(request)
    return origin, urlsplit(origin).hostname or ""


async def _json(request: Request) -> dict:
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415)
    try:
        data = json.loads(await request.body())
    except ValueError:
        raise HTTPException(400)
    if not isinstance(data, dict):
        raise HTTPException(400)
    return data


def _b64(data: dict, key: str) -> bytes:
    try:
        return pk.b64u_dec(str(data[key]))
    except (KeyError, ValueError):
        raise HTTPException(400)


def passkeys_for(user_id: int) -> list:
    with dbm.db() as c:
        return c.execute("SELECT id, name, created_at, last_used_at FROM passkeys WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()


templates.env.globals.update(passkeys_for=passkeys_for)


async def passkey_login_start(request: Request):
    public_rate_limit(request)
    await _json(request)
    if LOGIN_IP.blocked(client_ip(request)):
        raise HTTPException(429)
    return JSONResponse({"challenge": pk.new_challenge(), "rpId": _rp(request)[1], "timeout": pk.CHALLENGE_TTL * 1000,
                         "userVerification": "required"})


async def passkey_login_finish(request: Request):
    """Inloggning med passkey. Kräver användarverifiering på enheten och ersätter därför lösenord + engångskod."""
    public_rate_limit(request)
    data = await _json(request)
    ip = client_ip(request)
    if LOGIN_IP.blocked(ip):
        raise HTTPException(429)
    origin, rp_id = _rp(request)
    cred_id = str(data.get("id", ""))[:1400]
    with dbm.db() as c:
        row = c.execute("SELECT p.*, u.username, u.must_change_pw FROM passkeys p JOIN users u ON u.id = p.user_id "
                        "WHERE p.cred_id = ?", (cred_id,)).fetchone()
        try:
            if not row:
                raise pk.PasskeyError("unknown")
            count = pk.verify(row["public_key"], row["sign_count"], origin, rp_id, _b64(data, "clientDataJSON"),
                              _b64(data, "authenticatorData"), _b64(data, "signature"))
        except pk.PasskeyError as e:
            LOGIN_IP.hit(ip)
            log.warning("passkey_login_failed ip=%s reason=%s", ip, e)
            record("login_failed", f"Passkey · {ip}", username=row["username"] if row else None)
            return JSONResponse({"error": "Passkeyn kunde inte användas. Logga in med lösenord i stället."}, 401)
        c.execute("UPDATE passkeys SET sign_count = ?, last_used_at = datetime('now') WHERE id = ?", (count, row["id"]))
        old = request.cookies.get(cookie_name(request))
        if old:  # förhindra session fixation
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(old),))
        token = create_session(c, row["user_id"])
    log.info("login_ok ip=%s user=%s method=passkey", ip, row["username"])
    record("login", f"Passkey · {ip}", username=row["username"])
    resp = JSONResponse({"ok": True, "next": "/account" if row["must_change_pw"] else (_safe_next(data.get("next")) or "/")})
    set_session_cookie(resp, token, request)
    return resp


async def passkey_register_start(request: Request):
    user = auth(request)
    csrf_header(request, user)
    existing = passkeys_for(user["user_id"])
    if len(existing) >= pk.MAX_PER_USER:
        raise HTTPException(400, "Du har redan så många passkeys som går att ha.")
    with dbm.db() as c:
        ids = [r["cred_id"] for r in c.execute("SELECT cred_id FROM passkeys WHERE user_id = ?", (user["user_id"],))]
    return JSONResponse({
        "challenge": pk.new_challenge(user["user_id"]), "rp": {"id": _rp(request)[1], "name": "Bröllopsplaneraren"},
        "user": {"id": pk.b64u(str(user["user_id"]).encode()), "name": user["username"], "displayName": user["username"]},
        "pubKeyCredParams": [{"type": "public-key", "alg": -7}], "timeout": pk.CHALLENGE_TTL * 1000, "attestation": "none",
        "authenticatorSelection": {"residentKey": "required", "userVerification": "required"},
        "excludeCredentials": [{"type": "public-key", "id": i} for i in ids]})


async def passkey_register_finish(request: Request):
    user = auth(request)
    csrf_header(request, user)
    data = await _json(request)
    origin, rp_id = _rp(request)
    try:
        cred_id, public_key, count = pk.register(user["user_id"], origin, rp_id, _b64(data, "clientDataJSON"),
                                                 _b64(data, "attestationObject"))
    except pk.PasskeyError as e:
        log.warning("passkey_register_failed user=%s reason=%s", user["username"], e)
        raise HTTPException(400, "Passkeyn kunde inte sparas.")
    name = " ".join("".join(ch for ch in str(data.get("name", "")) if ch.isprintable()).split())[:40] or "Passkey"
    with dbm.db() as c:
        if c.execute("SELECT 1 FROM passkeys WHERE cred_id = ?", (cred_id,)).fetchone() \
                or c.execute("SELECT COUNT(*) FROM passkeys WHERE user_id = ?", (user["user_id"],)).fetchone()[0] >= pk.MAX_PER_USER:
            raise HTTPException(400, "Passkeyn finns redan.")
        c.execute("INSERT INTO passkeys (user_id, cred_id, public_key, sign_count, name) VALUES (?, ?, ?, ?, ?)",
                  (user["user_id"], cred_id, public_key, count, name))
    log.info("passkey_added user=%s", user["username"])
    return JSONResponse({"ok": True})


async def passkey_delete(request: Request):
    user = auth(request)
    await csrf_form(request, user)
    with dbm.db() as c:
        if not c.execute("DELETE FROM passkeys WHERE id = ? AND user_id = ?",
                         (request.path_params["key_id"], user["user_id"])).rowcount:
            raise HTTPException(404)
    log.info("passkey_removed user=%s", user["username"])
    return RedirectResponse("/account#passkeys", 303)


async def logout(request: Request):
    user = auth(request)
    await csrf_form(request, user)
    with dbm.db() as c:
        c.execute("DELETE FROM sessions WHERE token_hash = ?", (user["token_hash"],))
    resp = RedirectResponse("/login", 303)
    resp.delete_cookie(cookie_name(request), path="/", secure=cookie_secure(request), httponly=True, samesite="strict")
    return resp


# ======================================================================= konto
async def account(request: Request):
    user = auth(request)
    return render(request, "account.html", user, active="account")


def _current_pw_ok(user: dict, pw_hash: str, password: str) -> bool:
    """Kontroll av nuvarande lösenord i inloggat läge – räknas mot samma gräns som inloggningen,
    så en kapad session inte kan gissa lösenordet obegränsat."""
    ukey = "u:" + user["username"].lower()
    if LOGIN_USER.blocked(ukey):
        return False
    if not verify_pw(pw_hash, password):
        LOGIN_USER.hit(ukey)
        log.warning("current_pw_failed user=%s", user["username"])
        return False
    return True


async def account_password(request: Request):
    user = auth(request)
    form = await csrf_form(request, user)
    current, new, new2 = (str(form.get(k, ""))[:256] for k in ("current", "new", "new2"))
    with dbm.db() as c:
        u = c.execute("SELECT * FROM users WHERE id = ?", (user["user_id"],)).fetchone()
        if not _current_pw_ok(user, u["pw_hash"], current):
            err = "Nuvarande lösenord är fel, eller för många försök – vänta 15 minuter."
        elif new != new2:
            err = "De nya lösenorden matchar inte."
        elif new == current:
            err = "Välj ett nytt lösenord."
        else:
            err = password_problem(new, u["username"])
        if err:
            return render(request, "account.html", user, status=400, pw_error=err, active="account")
        c.execute("UPDATE users SET pw_hash = ?, must_change_pw = 0 WHERE id = ?", (hash_pw(new), u["id"]))
        c.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?", (u["id"], user["token_hash"]))
    log.info("password_changed user=%s", user["username"])
    return render(request, "account.html", auth(request), pw_ok=True, active="account")


async def totp_start(request: Request):
    user = auth(request)
    if user["has_totp"]:  # byte kräver att den stängs av först, med lösenord
        raise HTTPException(400, "Tvåstegsverifiering är redan aktiverad.")
    await csrf_form(request, user)
    secret = new_totp_secret()
    with dbm.db() as c:
        c.execute("UPDATE sessions SET totp_pending = ? WHERE token_hash = ?", (secret, user["token_hash"]))
    uri = totp_uri(secret, user["username"])
    return render(request, "account.html", user, active="account", totp_secret=secret,
                  totp_secret_spaced=" ".join(secret[i:i + 4] for i in range(0, len(secret), 4)),
                  totp_uri=uri, totp_qr=Markup(qr_svg(uri)))  # SVG genereras av oss själva → säker


async def totp_confirm(request: Request):
    user = auth(request)
    if user["has_totp"]:  # byte kräver att den stängs av först, med lösenord
        raise HTTPException(400, "Tvåstegsverifiering är redan aktiverad.")
    form = await csrf_form(request, user)
    secret = user.get("totp_pending")
    step = verify_totp(secret, str(form.get("code", "")), None) if secret else None
    if step is None:
        return render(request, "account.html", user, status=400, active="account",
                      totp_error="Koden stämde inte. Starta om aktiveringen och försök igen.")
    with dbm.db() as c:
        c.execute("UPDATE users SET totp_secret = ?, totp_last_step = ? WHERE id = ?", (secret, step, user["user_id"]))
        c.execute("UPDATE sessions SET totp_pending = NULL WHERE token_hash = ?", (user["token_hash"],))
        c.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?", (user["user_id"], user["token_hash"]))
    log.info("totp_enabled user=%s", user["username"])
    return render(request, "account.html", auth(request), active="account", totp_ok="Tvåstegsverifiering är aktiverad.")


async def totp_disable(request: Request):
    user = auth(request)
    form = await csrf_form(request, user)
    with dbm.db() as c:
        u = c.execute("SELECT pw_hash FROM users WHERE id = ?", (user["user_id"],)).fetchone()
        if not _current_pw_ok(user, u["pw_hash"], str(form.get("password", ""))[:256]):
            return render(request, "account.html", user, status=400, active="account",
                          totp_error="Fel lösenord, eller för många försök – vänta 15 minuter.")
        c.execute("UPDATE users SET totp_secret = NULL, totp_last_step = NULL WHERE id = ?", (user["user_id"],))
    log.info("totp_disabled user=%s", user["username"])
    return render(request, "account.html", auth(request), active="account", totp_ok="Tvåstegsverifiering är avstängd.")


def create_ics_token(user: dict) -> str:
    """Ny personlig kalenderlänk; den gamla slutar fungera. Bara hashen sparas."""
    token = new_token(32)
    with dbm.db() as c:
        c.execute("UPDATE users SET ics_token_hash = ? WHERE id = ?", (token_hash(token), user["user_id"]))
    log.info("ics_created user=%s", user["username"])
    return token


async def ics_token(request: Request):
    """Skapar (eller återkallar) personlig kalenderprenumeration. Länken visas bara en gång."""
    user = auth(request)
    form = await csrf_form(request, user)
    with dbm.db() as c:
        if form.get("action") == "revoke":
            c.execute("UPDATE users SET ics_token_hash = NULL WHERE id = ?", (user["user_id"],))
            log.info("ics_revoked user=%s", user["username"])
            return render(request, "account.html", auth(request), active="account", ics_ok="Kalenderlänken är återkallad.")
    token = create_ics_token(user)
    return render(request, "account.html", auth(request), active="account",
                  ics_url=f"{public_base(request)}/cal/{token}.ics")


# ======================================================================= användare (admin)
def _users():
    with dbm.db() as c:
        return c.execute("SELECT id, username, role, totp_secret IS NOT NULL AS has_totp, created_at "
                         "FROM users ORDER BY username").fetchall()


async def users_view(request: Request):
    user = auth(request, admin=True)
    if request.method == "GET":
        return render(request, "users.html", user, users=_users(), roles=ROLES, active="users")
    form = await csrf_form(request, user)
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))[:256]
    role = str(form.get("role", ""))
    if not USERNAME_RE.fullmatch(username):
        err = "Användarnamn: 3–32 tecken, bokstäver a–z, siffror, . _ -"
    elif role not in dict(ROLES):
        err = "Ogiltig roll."
    else:
        err = password_problem(password, username)
    if not err:
        with dbm.db() as c:
            if c.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                err = "Användarnamnet finns redan."
            else:
                c.execute("INSERT INTO users (username, pw_hash, role, must_change_pw) VALUES (?,?,?,1)",
                          (username, hash_pw(password), role))
                log.info("user_created user=%s role=%s by=%s", username, role, user["username"])
    return render(request, "users.html", user, status=400 if err else 200, users=_users(), roles=ROLES,
                  active="users", error=err,
                  ok=None if err else f"Användaren {username} skapades. De måste byta lösenord vid första inloggning.")


async def user_delete(request: Request):
    user = auth(request, admin=True)
    await csrf_form(request, user)
    uid = request.path_params["user_id"]
    if uid == user["user_id"]:
        raise HTTPException(400, "Du kan inte ta bort dig själv.")
    with dbm.db() as c:
        c.execute("DELETE FROM users WHERE id = ?", (uid,))
    log.info("user_deleted id=%s by=%s", uid, user["username"])
    return RedirectResponse("/users", 303)


def bootstrap_admin() -> None:
    import os
    with dbm.db() as c:
        if c.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return
        username = os.environ.get("ADMIN_USERNAME", "admin").strip() or "admin"
        password = os.environ.get("ADMIN_PASSWORD", "")
        generated = bool(password_problem(password, username))
        if generated:
            password = secrets.token_urlsafe(15)
        c.execute("INSERT INTO users (username, pw_hash, role, must_change_pw) VALUES (?,?, 'admin', 1)",
                  (username, hash_pw(password)))
    if generated:
        log.warning("=" * 60)
        log.warning("Första admin skapad. Användare: %s  Engångslösenord: %s", username, password)
        log.warning("Du måste byta lösenord vid första inloggningen.")
        log.warning("=" * 60)
    else:
        log.warning("Första admin '%s' skapad från ADMIN_PASSWORD. Ta bort variabeln nu.", username)


routes = [
    Route("/login", login, methods=["GET", "POST"]),
    Route("/login/passkey/start", passkey_login_start, methods=["POST"]),
    Route("/login/passkey/finish", passkey_login_finish, methods=["POST"]),
    Route("/account/passkey/start", passkey_register_start, methods=["POST"]),
    Route("/account/passkey/finish", passkey_register_finish, methods=["POST"]),
    Route("/account/passkey/{key_id:id}/ta-bort", passkey_delete, methods=["POST"]),
    Route("/logout", logout, methods=["POST"]),
    Route("/account", account),
    Route("/account/password", account_password, methods=["POST"]),
    Route("/account/totp/start", totp_start, methods=["POST"]),
    Route("/account/totp/confirm", totp_confirm, methods=["POST"]),
    Route("/account/totp/disable", totp_disable, methods=["POST"]),
    Route("/account/ics", ics_token, methods=["POST"]),
    Route("/users", users_view, methods=["GET", "POST"]),
    Route("/users/{user_id:id}/delete", user_delete, methods=["POST"]),
]
