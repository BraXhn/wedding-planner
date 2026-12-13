"""Aktivitet: en tidslinje över gästernas besök i portalen, OSA-svar och inloggningar – bara för administratörer.

Gästernas IP-adresser sparas inte (namn och tid räcker); inloggningar sparas med IP, som i containerloggen.
Ett besök loggas högst en gång per halvtimme och gäst. Raderna rensas efter RETENTION_DAYS."""
import datetime as dt

from starlette.requests import Request
from starlette.routing import Route

from . import db as dbm
from .core import auth, log, render

RETENTION_DAYS = 90
VISIT_GAP_MINUTES = 30
PAGE_SIZE = 200
KINDS = {"visit": "Besök", "rsvp": "OSA-svar", "login": "Inloggning", "login_failed": "Misslyckad inloggning",
         "vendor": "Leverantör"}
FILTERS = [("", "Allt"), ("guests", "Gästernas besök"), ("rsvp", "OSA-svar"), ("logins", "Inloggningar")]
_FILTER_KINDS = {"guests": ("visit",), "rsvp": ("rsvp",), "logins": ("login", "login_failed")}


def record(kind: str, detail: str = "", guest_id: int | None = None, username: str | None = None,
           vendor_id: int | None = None) -> None:
    """Sparar en händelse. Får aldrig störa det som loggas – fel sväljs och skrivs i loggen."""
    try:
        with dbm.db() as c:
            c.execute("INSERT INTO activity (kind, guest_id, vendor_id, username, detail) VALUES (?, ?, ?, ?, ?)",
                      (kind, guest_id, vendor_id, (username or "")[:64] or None, detail[:300]))
    except Exception as e:  # noqa: BLE001
        log.warning("activity_failed error=%s: %s", type(e).__name__, e)


def record_visit(kind: str, detail: str, guest_id: int | None = None, vendor_id: int | None = None) -> None:
    """Ett besök per halvtimme och gäst/leverantör – inte en rad per sidvisning."""
    col, val = ("guest_id", guest_id) if guest_id is not None else ("vendor_id", vendor_id)
    try:
        with dbm.db() as c:
            recent = c.execute(f"SELECT 1 FROM activity WHERE kind = ? AND {col} = ? AND at > datetime('now', ?) LIMIT 1",
                               (kind, val, f"-{VISIT_GAP_MINUTES} minutes")).fetchone()
    except Exception as e:  # noqa: BLE001
        log.warning("activity_failed error=%s: %s", type(e).__name__, e)
        return
    if not recent:
        record(kind, detail, guest_id=guest_id, vendor_id=vendor_id)


def purge() -> int:
    with dbm.db() as c:
        return c.execute("DELETE FROM activity WHERE at < datetime('now', ?)", (f"-{RETENTION_DAYS} days",)).rowcount


def _local(utc: str) -> dt.datetime:
    return dt.datetime.fromisoformat(utc).replace(tzinfo=dt.timezone.utc).astimezone()


async def activity_view(request: Request):
    user = auth(request, admin=True)
    qp = request.query_params
    flt = qp.get("f", "") if qp.get("f", "") in dict(FILTERS) else ""
    where, params = [], []
    if flt:
        kinds = _FILTER_KINDS[flt]
        where.append(f"a.kind IN ({', '.join('?' * len(kinds))})")
        params += kinds
    guest = None
    if qp.get("gast", "").isdigit() and len(qp["gast"]) < 12:
        where.append("a.guest_id = ?")
        params.append(int(qp["gast"]))
    before = int(qp["fore"]) if qp.get("fore", "").isdigit() and len(qp["fore"]) < 15 else None
    if before:
        where.append("a.id < ?")
        params.append(before)
    with dbm.db() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT a.*, g.name AS guest, v.name AS vendor FROM activity a LEFT JOIN guests g ON g.id = a.guest_id "
            "LEFT JOIN vendors v ON v.id = a.vendor_id" + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY a.id DESC LIMIT ?", params + [PAGE_SIZE + 1])]
        if qp.get("gast", "").isdigit() and len(qp["gast"]) < 12:
            guest = c.execute("SELECT id, name FROM guests WHERE id = ?", (int(qp["gast"]),)).fetchone()
    more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    days = {}
    for r in rows:
        at = _local(r["at"])
        r["time"], r["label"] = at.strftime("%H:%M"), KINDS.get(r["kind"], r["kind"])
        days.setdefault(at.date(), []).append(r)
    return render(request, "activity.html", user, days=list(days.items()), filters=FILTERS, flt=flt, guest=guest,
                  more=rows[-1]["id"] if more and rows else None, retention=RETENTION_DAYS, active="activity")


routes = [Route("/aktivitet", activity_view)]
