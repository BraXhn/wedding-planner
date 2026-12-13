import base64, os, email.policy, re, sys, io, json, time, uuid, sqlite3, urllib.request, urllib.parse, http.cookiejar
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from app.security import format_code, totp_now
from PIL import Image
S = sys.argv[2]; B = "http://127.0.0.1:" + __import__("os").environ.get("TEST_PORT", "8099")
PW = re.search(r"Engångslösenord: (\S+)", open(sys.argv[1]).read()).group(1)
DB = sqlite3.connect(S + "/data/wedding.db"); DB.row_factory = sqlite3.Row
q = lambda sql, *a: DB.execute(sql, a).fetchall()
results = []
def ok(c, m): results.append(c); print(("PASS " if c else "FAIL ") + m)

class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
def client():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedir)
def req(op, path, data=None, follow=True, headers=None, raw=None, method=None):
    body = raw if raw is not None else (urllib.parse.urlencode(data).encode() if data is not None else None)
    for _ in range(5):
        r = urllib.request.Request(B + path, body, headers=headers or {}, method=method)
        try:
            resp = op.open(r); return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303) and follow:
                path = e.headers["location"]; body = None; headers = None; method = None; continue
            return e.code, e.headers, e.read()
def read_mail():
    import email, email.header
    out = []
    for blk in open(S + "/mail.txt").read().split("=====\n"):
        if "\n" not in blk: continue
        m = email.message_from_string(blk.split("\n", 1)[1], policy=email.policy.default)
        out.append(str(m["Subject"]) + "\n" + m.get_content())
    return "\n".join(out)
def html(t): return t[2].decode("utf-8", "replace")
def csrf(h): return re.search(r'name="csrf" value="([^"]+)"', h).group(1)
def multipart(fields, files):
    bnd = uuid.uuid4().hex; out = io.BytesIO()
    for k, v in fields.items():
        out.write(f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for name, (fn, data, ct) in files:
        out.write(f'--{bnd}\r\nContent-Disposition: form-data; name="{name}"; filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode())
        out.write(data); out.write(b"\r\n")
    out.write(f"--{bnd}--\r\n".encode())
    return out.getvalue(), {"Content-Type": f"multipart/form-data; boundary={bnd}"}

# ---------------------------------------------------------------- inloggning & grund
a = client()
r = req(a, "/login", {"username": "testadmin", "password": PW}); c = csrf(html(r))
NEW = "Korrekt-Häst-Batteri-Häftklammer"
r = req(a, "/account/password", {"csrf": c, "current": PW, "new": NEW, "new2": NEW}); ok("bytt" in html(r), "inloggning + lösenordsbyte")
r = req(a, "/"); ok(r[0] == 200 and "Gästbilder" in html(r), "översikt med nya kort")

# ---------------------------------------------------------------- inställningar + automatiska deadlines
SET = {"csrf": c, "couple_names": "Anna & Erik", "wedding_date": "2027-06-12", "wedding_time": "14:00",
     "venue": "Ulriksdals slott", "address": "Slottsvägen 1", "rsvp_deadline": "2027-04-01", "total_budget": "250000",
     "info_text": "Välkomna!", "directions": "Buss 503", "accommodation": "Hotell X", "gift_info": "Swish 123",
     "photos_enabled": "on", "photo_quota_mb": "500",
     "invite_subject": "Inbjudan {brudpar} {__class__}", "invite_body": "Hej {namn}! {länk} {datum} {0.__class__}",
     "reminder_subject": "Påminnelse", "reminder_body": "Svara {länk}", "notify_email": "louise@example.se; anton@example.se",
       "swish_number": "+46 70-123 45 67", "swish_message": "Bröllopsgåva", "capsule_enabled": "on", "digest_enabled": "on"}
r = req(a, "/settings", SET)
h = html(r); ok("Sparat" in h and "deadlines" in h, "inställningar sparas + deadlines fylls i")
ok(q("SELECT value FROM settings WHERE key='notify_email'")[0][0] == "louise@example.se, anton@example.se", "aviseringsadresser normaliseras")
r = req(a, "/settings", {"csrf": c, "notify_email": "louise@example.se, inte-en-adress"})
ok(r[0] == 400 and "ogiltig adress" in html(r), "ogiltig aviseringsadress nekas")
ok(q("SELECT value FROM settings WHERE key='swish_number'")[0][0] == "0701234567", "Swish-nummer normaliseras")
r = req(a, "/settings", {**SET, "swish_number": "12345"}); ok(r[0] == 400 and "Swish-nummer" in html(r), "ogiltigt Swish-nummer nekas")
r = req(a, "/settings", {**SET, "swish_message": "a;b"}); ok(r[0] == 400 and "Meddelande i Swish" in html(r), "semikolon i Swish-meddelandet nekas")
d = q("SELECT due_date FROM tasks WHERE title LIKE 'Begär hindersprövning%'")[0][0]
ok(d == "2027-05-12", f"hindersprövning-deadline = 1 mån före ({d})")
ok(q("SELECT due_date FROM tasks WHERE period='Efteråt' LIMIT 1")[0][0] == "2027-07-12", "efteråt-deadline")
ok(q("SELECT COUNT(*) FROM tasks WHERE COALESCE(due_date,'')=''")[0][0] == 0, "alla uppgifter fick deadline")
own = q("SELECT id FROM tasks WHERE title LIKE 'Boka fotograf%'")[0][0]
DB.execute("UPDATE tasks SET due_date = '2026-12-24' WHERE id = ?", (own,)); DB.commit()
h = html(req(a, "/settings", {**SET, "wedding_date": "2027-08-14"}))
ok(q("SELECT due_date FROM tasks WHERE title LIKE 'Begär hindersprövning%'")[0][0] == "2027-07-14" and "flyttades" in h,
   "nytt bröllopsdatum flyttar uträknade deadlines")
ok(q("SELECT due_date FROM tasks WHERE id=?", own)[0][0] == "2026-12-24", "egna deadlines rörs inte vid nytt datum")
req(a, "/settings", SET)
ok(q("SELECT due_date FROM tasks WHERE title LIKE 'Begär hindersprövning%'")[0][0] == "2027-05-12", "och tillbaka igen")

# ---------------------------------------------------------------- bord & placering
for name, seats in (("Bord 1", 4), ("Bord 2", 8)):
    req(a, "/m/tables/new", {"csrf": c, "name": name, "seats": seats, "shape": "Runt", "sort_no": 0})
t1, t2 = [r_[0] for r_ in q("SELECT id FROM tables ORDER BY id")]
def add_guest(name, n=2, email=""):
    req(a, "/m/guests/new", {"csrf": c, "name": name, "invited_count": n, "rsvp": "pending", "side": "Gemensam", "email": email})
    return q("SELECT id, rsvp_token FROM guests WHERE name=?", name)[0]
gA = add_guest("Familjen Andersson", 3, "a@example.se")
gB = add_guest("Bertil", 1, "b@example.se")
gC = add_guest("Cecilia & Carl", 2)
r = req(a, f"/m/guests/{gA[0]}", {"csrf": c, "name": "Familjen Andersson", "invited_count": 3, "rsvp": "pending", "side": "Gemensam", "table_id": "9999"})
ok(r[0] == 400 and "ogiltigt val" in html(r), "ogiltigt bord-id nekas")
J = {"Content-Type": "application/json", "X-CSRF-Token": c}
r = req(a, "/seating/assign", raw=json.dumps({"guest_id": gA[0], "table_id": t1}).encode(), headers=J)
ok(r[0] == 200 and q("SELECT table_id FROM guests WHERE id=?", gA[0])[0][0] == t1, "placering via dra-och-släpp-API")
r = req(a, "/seating/assign", raw=json.dumps({"guest_id": gB[0], "table_id": t1}).encode(), headers={"Content-Type": "application/json"})
ok(r[0] == 403, "placering utan CSRF-header nekas")
r = req(a, "/seating/assign", raw=b"guest_id=1&table_id=1", headers={"Content-Type": "application/x-www-form-urlencoded", "X-CSRF-Token": c})
ok(r[0] == 415, "placering måste vara JSON")
r = req(a, "/seating/assign", raw=json.dumps({"guest_id": gB[0], "table_id": 9999}).encode(), headers=J); ok(r[0] == 404, "okänt bord 404")
ok(req(a, "/seating/assign", raw=b'{"guest_id": 1e400}', headers=J)[0] == 400
   and req(a, "/seating/assign", raw=json.dumps({"guest_id": 10**20}).encode(), headers=J)[0] == 400, "orimligt stort id i placering → 400")
ok(req(a, "/m/guests/99999999999999999999")[0] == 404, "orimligt stort id i adressen → 404")
req(a, "/seating/assign", raw=json.dumps({"guest_id": gB[0], "table_id": t1}).encode(), headers=J)
r = req(a, "/seating"); h = html(r)
ok("4</b>/4" in h or "<b data-used>4</b>/4" in h, "kapacitet räknas (3+1 av 4)")
req(a, "/seating/assign", raw=json.dumps({"guest_id": gC[0], "table_id": t1}).encode(), headers=J)
ok('seat-table runt over' in html(req(a, "/seating")), "överfullt bord markeras")
r = req(a, "/m/guests"); ok("Bord 1" in html(r), "bordsnamn i gästlistan")
req(a, f"/m/tables/{t2}/delete", {"csrf": c})
req(a, "/seating/assign", raw=json.dumps({"guest_id": gC[0], "table_id": None}).encode(), headers=J)
ok(q("SELECT table_id FROM guests WHERE id=?", gC[0])[0][0] is None, "flytta tillbaka till ”utan bord”")

# ---------------------------------------------------------------- gästportal, OSA + tal
p = client()
r = req(p, f"/r/{gA[1]}"); h = html(r)
ok(r[0] == 200 and "Information" in h and "/info" in h, "gästportal med flikar")
FAM = {"answer": "yes", "name_1": "Anders", "coming_1": "on", "allergy_1": "Nötter", "name_2": "Annika", "coming_2": "on",
       "name_3": "Albin", "coming_3": "on"}
r = req(p, f"/r/{gA[1]}", {**FAM, "speech": "on"})
ok(q("SELECT COUNT(*) FROM speeches WHERE guest_id=? AND status='Anmäld'", gA[0])[0][0] == 1, "talanmälan via OSA → talarlistan")
req(p, f"/r/{gA[1]}", FAM)
ok(q("SELECT status FROM speeches WHERE guest_id=?", gA[0])[0][0] == "Struken", "ångrat tal → struket")
for _ in range(30):
    if "OSA: Familjen Andersson kommer (3 av 3)" in read_mail(): break
    time.sleep(0.1)
m = read_mail()
ok("OSA: Familjen Andersson kommer (3 av 3)" in m and "- Anders (allergi/specialkost: N" in m and "- Albin" in m
   and "Vill h" in m and f"/m/guests/{gA[0]}" in m, "brudparet får mejl när någon svarar på OSA")
ok(q("SELECT COUNT(*) FROM mail_log WHERE kind='notify' AND ok=1")[0][0] >= 2, "aviseringen går till båda adresserna")
pp = q("SELECT pos, name, attending, allergies FROM guest_people WHERE guest_id=? ORDER BY pos", gA[0])
ok([tuple(x) for x in pp] == [(1, "Anders", 1, "Nötter"), (2, "Annika", 1, ""), (3, "Albin", 1, "")]
   and q("SELECT attending FROM guests WHERE id=?", gA[0])[0][0] == 3, "OSA sparar namn och allergi per person")
h = html(req(p, f"/r/{gA[1]}")); ok('value="Annika"' in h and 'value="Nötter"' in h, "OSA-formuläret visar sparade personer")
r = req(a, f"/m/guests/{gA[0]}/people", {"csrf": c, "name_1": "Anders", "coming_1": "on", "allergy_1": "Nötter",
                                         "name_2": "Annika", "name_3": "Albin", "coming_3": "on"})
ok(q("SELECT attending FROM guests WHERE id=?", gA[0])[0][0] == 2, "admin bockar ur en person → antal som kommer räknas om")
ok(req(a, f"/m/guests/{gA[0]}/people", {"csrf": c, "name_1": "Anders"})[0] == 400, "admin: minst en måste komma vid ”Kommer”")
ok(req(a, f"/m/guests/{gA[0]}/people", {"name_1": "X", "coming_1": "on"})[0] == 403, "personer kräver CSRF")
req(a, f"/m/guests/{gA[0]}/people", {"csrf": c, **{k: v for k, v in FAM.items() if k != "answer"}, "allergy_2": "Gluten, nötter", "allergy_3": "<i>Soja"})

# ---------------------------------------------------------------- veckobrev
open(S + "/mail.txt", "w").close()
r = req(a, "/mail/veckobrev", {"csrf": c})
ok(r[0] == 200 and "Veckobrevet är skickat" in html(r), "veckobrev: skicka nu")
m = read_mail()
ok("Veckobrev:" in m and "personer kommer" in m and "Nya svar den senaste veckan" in m and "Familjen Andersson: kommer (3)" in m
   and "/\n" in m.replace("\r", ""), "veckobrev: nya svar, OSA-läge och länk")
ok(req(a, "/mail/veckobrev", {"csrf": "fel"})[0] == 403 and req(client(), "/mail/veckobrev", {"csrf": c}, follow=False)[0] == 303,
   "veckobrev kräver CSRF och inloggning")

# ---------------------------------------------------------------- frågor och svar i gästportalen
ok("Frågor och svar" not in html(req(p, f"/r/{gA[1]}/info")), "FAQ: inget avsnitt när listan är tom")
req(a, "/m/faq/new", {"csrf": c, "question": "Får barn följa med?", "answer": "Ja, alla barn är välkomna.\nSäg till om barnstol.", "sort_no": "1"})
req(a, "/m/faq/new", {"csrf": c, "question": "<b>Parkering?</b>", "answer": "Finns vid slottet.", "sort_no": "0"})
h = html(req(p, f"/r/{gA[1]}/info"))
ok("Frågor och svar" in h and h.index("Parkering") < h.index("Får barn") and "&lt;b&gt;Parkering" in h,
   "FAQ: frågorna visas i gästportalen, sorterade och escapade")
ok(req(a, "/m/faq/new", {"csrf": c, "question": "Utan svar"})[0] == 400, "FAQ: svar krävs")

# ---------------------------------------------------------------- egna OSA-frågor
qid = {r[0]: r[1] for r in q("SELECT label, id FROM questions")}
q_ride, q_stay, q_chair = qid["Behöver ni skjuts från stationen?"], qid["Var bor ni under helgen?"], qid["Behöver ni barnstol?"]
h = html(req(p, f"/r/{gA[1]}"))
ok(all(f'name="q_{i}"' in h for i in (q_ride, q_stay, q_chair)) and "Hotellet vi tipsat om" in h, "OSA-frågor: förslagen visas i formuläret")
r = req(p, f"/r/{gA[1]}", {**FAM, f"q_{q_stay}": "Slottet"})
ok(r[0] == 400 and "Ogiltigt val" in html(r), "OSA-frågor: ogiltigt alternativ nekas")
req(p, f"/r/{gA[1]}", {**FAM, f"q_{q_ride}": "ja", f"q_{q_stay}": "Hotellet vi tipsat om", f"q_{q_chair}": "nej"})
ok({r[0]: r[1] for r in q("SELECT question_id, value FROM answers WHERE guest_id=?", gA[0])}
   == {q_ride: "ja", q_stay: "Hotellet vi tipsat om", q_chair: "nej"}, "OSA-frågor: svaren sparas")
for _ in range(30):
    if "Behöver ni skjuts från stationen? ja" in read_mail(): break
    time.sleep(0.1)
ok("stationen? ja" in read_mail(), "OSA-frågor: svaren står i mejlet till brudparet")
req(a, f"/m/questions/{q_chair}", {"csrf": c, "label": "Behöver ni barnstol?", "kind": "yesno", "options": "", "sort_no": "2"})
ok(f'name="q_{q_chair}"' not in html(req(p, f"/r/{gA[1]}")), "OSA-frågor: avstängd fråga visas inte för gästerna")
h = html(req(a, "/rapport/svar"))
ok("Familjen Andersson" in h and "Avstängd" in h and "1 hushåll (3 pers.)" in h, "OSA-frågor: sammanställning med antal personer")
ok(f"Familjen Andersson;3;ja;Hotellet vi tipsat om;nej" in req(a, "/rapport/svar.csv")[2].decode("utf-8-sig"), "OSA-frågor: CSV")
ok("Var bor ni under helgen?" in html(req(a, f"/m/guests/{gA[0]}")), "OSA-frågor: svaren syns på gästsidan")
req(a, "/m/questions/new", {"csrf": c, "label": "<i>Ny</i> fråga?", "kind": "text", "enabled": "on", "sort_no": "9"})
ok("&lt;i&gt;Ny" in html(req(p, f"/r/{gA[1]}")), "OSA-frågor: egen fråga visas och escapas")
req(a, f"/m/guests/{gA[0]}/people", {"csrf": c, **{k: v for k, v in FAM.items() if k != "answer"}, "allergy_2": "Gluten, nötter", "allergy_3": "<i>Soja"})

# ---------------------------------------------------------------- rapporter: mat, bordskort, placeringslista
tname = q("SELECT t.name FROM tables t JOIN guests g ON g.table_id = t.id WHERE g.id=?", gA[0])[0][0]
h = html(req(a, "/rapport/mat"))
ok("Anders" in h and "Nötter" in h and "<strong>2</strong> × nötter" in h and "<strong>1</strong> × gluten" in h,
   "matrapport: allergier per person och sammanställning")
ok("&lt;i&gt;Soja" in h and "<i>Soja" not in h, "matrapport escapar allergitext")
body = req(a, "/rapport/mat.csv")[2].decode("utf-8-sig")
ok(f"{tname};Anders;Familjen Andersson;Nötter" in body, "matrapport som CSV")
h = html(req(a, "/seating/kort"))
ok(h.count('class="place-card"') == 3 and "Albin" in h and tname in h, "bordskort: ett per person som kommer")
h = html(req(a, "/seating/lista"))
ok(h.index("Albin") < h.index("Anders") < h.index("Annika"), "placeringslista i bokstavsordning")
ok(req(client(), "/rapport/mat", follow=False)[0] == 303 and req(client(), "/seating/kort", follow=False)[0] == 303,
   "rapporter kräver inloggning")
req(a, f"/m/guests/{gA[0]}/people", {"csrf": c, **{k: v for k, v in FAM.items() if k != "answer"}})
r = req(p, f"/r/{gA[1]}/info"); h = html(r)
ok("Buss 503" in h and "Hotell X" in h, "informationssida")
for t, title in (("15:00", "Vigsel i parken"), ("01:00", "Nattmat"), ("18:00", "Middag")):
    req(a, "/m/timeline/new", {"csrf": c, "time": t, "title": title, "public": "on"})
r = req(p, f"/r/{gA[1]}/brollop.ics"); body = r[2].decode()
ok(r[0] == 200 and "BEGIN:VEVENT" in body and "DTSTART:20270612T140000" in body and "\r\n" in body, "gästens .ics")
ok("DTSTART:20270613T010000" in body and "DTSTART:20270612T150000" in body, "programpunkt efter midnatt hamnar på dagen efter i .ics")
h = html(req(p, f"/r/{gA[1]}/info"))
ok(h.index("Vigsel i parken") < h.index("Middag") < h.index("Nattmat"), "programmet sorterar nattens punkter sist")
h = html(req(a, "/m/timeline"))
ok(h.index("Vigsel i parken") < h.index("Middag") < h.index("Nattmat"), "körschemat sorterar nattens punkter sist")
h = html(req(a, "/dagen"))
ok("Förhandsvisa" in h and h.index("Vigsel i parken") < h.index("Nattmat"), "dagen: hela körschemat före bröllopet")
h = html(req(a, "/dagen?tid=19:30"))
now_box = h.split('class="card now"')[1].split("</section>")[0]
ok("Middag" in now_box and "Nattmat" in h.split("Härnäst")[1].split("</section>")[0], "dagen: nu = senast startade punkt, härnäst = nästa")
ok("om 5 h 30 min" in h, "dagen: tid kvar till nästa punkt räknas över midnatt")
h = html(req(a, "/dagen?tid=02:00"))
ok("Nattmat" in h.split('class="card now"')[1].split("</section>")[0], "dagen: efter midnatt är nattens punkt aktuell")
ok(req(a, "/dagen?tid=25:99")[0] == 200 and "Förhandsvisa" in html(req(a, "/dagen?tid=25:99")), "dagen: ogiltig tid ignoreras")

# ---------------------------------------------------------------- önskelista
req(a, "/m/wishlist/new", {"csrf": c, "title": "Kaffemaskin", "quantity": 1, "price": "3000", "url": "https://shop.example/kaffe"})
gift = q("SELECT id FROM wishlist")[0][0]
p2 = client()
r = req(p, f"/r/{gA[1]}/gifts", {"gift_id": gift, "action": "reserve"}); ok("Ni har reserverat" in html(r), "gäst A reserverar")
r = req(p2, f"/r/{gB[1]}/gifts", {"gift_id": gift, "action": "reserve"}); ok(r[0] == 409, "gäst B kan inte ta samma (409)")
r = req(p2, f"/r/{gB[1]}/gifts", {"gift_id": gift, "action": "release"})
ok(q("SELECT COUNT(*) FROM gift_reservations")[0][0] == 1, "gäst B kan inte släppa A:s reservation")
h = html(req(a, "/m/wishlist")); ok("1 / 1" in h and "Andersson" not in h, "brudparet ser antal men inte vem")
req(p, f"/r/{gA[1]}/gifts", {"gift_id": gift, "action": "release"})
ok(q("SELECT COUNT(*) FROM gift_reservations")[0][0] == 0, "gäst A ångrar")
ok(req(client(), f"/r/{gB[1]}/gifts", {"gift_id": "9" * 25, "action": "reserve"})[0] == 400, "orimligt stort present-id → 400")
ok('rel="noopener noreferrer nofollow"' in html(req(p, f"/r/{gA[1]}/gifts")), "externa länkar med noopener")
h = html(req(p, f"/r/{gA[1]}/gifts"))
ok("Swisha en gåva" in h and 'value="070-123 45 67"' in h and h.count("<svg") >= 1, "Swish-QR och nummer i gästportalen")

# ---------------------------------------------------------------- kalenderprenumeration
r = req(a, "/account/ics", {"csrf": c, "action": "create"}); feed = re.search(r'id="icsurl" value="[^"]+(/cal/[^"]+)"', html(r)).group(1)
r = req(client(), feed); body = r[2].decode()
ok(r[0] == 200 and "Att göra:" in body and "Sista dag för OSA" in body, "personlig kalenderprenumeration")
req(a, "/account/ics", {"csrf": c, "action": "revoke"})
ok(req(client(), feed)[0] == 404, "återkallad kalenderlänk slutar fungera")

# ---------------------------------------------------------------- bilder
r = req(a, "/photos"); h = html(r)
ptok = re.search(r'id="upurl" value="[^"]*/p/([^"]+)"', h).group(1)
ok("<svg" in h, "QR-kod på bildsidan")
def jpeg_with_gps():
    im = Image.new("RGB", (4000, 3000), (200, 100, 50))
    exif = Image.Exif(); exif[0x010F] = "SpionKamera"; gps = exif.get_ifd(0x8825); gps[2] = (59.0, 19.0, 0.0)
    b = io.BytesIO(); im.save(b, "JPEG", exif=exif.tobytes()); return b.getvalue()
raw = jpeg_with_gps()
ok(b"SpionKamera" in raw, "(testbild har EXIF)")
body, hd = multipart({"name": "Moster Agda"}, [("photos", ("IMG_1.jpg", raw, "image/jpeg")), ("photos", ("evil.jpg", b"<script>alert(1)</script>", "image/jpeg"))])
r = req(client(), f"/p/{ptok}", raw=body, headers=hd); h = html(r)
ok("1 bild" in h and "kunde inte läsas" in h, "uppladdning: bild sparas, falsk bild nekas")
f = q("SELECT file, width FROM photos")[0]
stored = open(f"{S}/data/photos/{f['file']}", "rb").read()
ok(b"SpionKamera" not in stored and b"Exif" not in stored[:200] and f["width"] == 2560, "EXIF/GPS borttaget, nedskalad till 2560px")
b = io.BytesIO(); Image.new("L", (9000, 9000)).save(b, "PNG")
body, hd = multipart({}, [("photos", ("bomb.png", b.getvalue(), "image/png"))])
r = req(client(), f"/p/{ptok}", raw=body, headers=hd); ok("kunde inte läsas" in html(r), "dekomprimeringsbomb (81 MP) nekas")
ok(req(client(), f"/p/{'x'*24}")[0] == 404, "fel uppladdningstoken 404")
ok(req(client(), f"/p/{ptok}/img/{f['file']}")[0] == 404, "galleri avstängt → bilder ej publika")
ok(req(a, f"/photos/img/{f['file']}")[0] == 200, "admin ser bilden")
ok(req(a, "/photos/img/..%2Fwedding.db")[0] == 404 and req(a, "/photos/img/../wedding.db")[0] == 404, "path traversal på bilder")
body, hd = multipart({"name": "Någon annan"}, [("photos", ("p.jpg", raw, "image/jpeg"))])
r = req(p, f"/r/{gA[1]}/photos", raw=body, headers=hd)
last = q("SELECT guest_id, uploader FROM photos ORDER BY id DESC LIMIT 1")[0]
ok(last[0] == gA[0], "uppladdning via gästportal kopplas till gästen")
ok(last[1] == "Familjen Andersson", "gäst kan inte ange annat uppladdarnamn")
chid = q("SELECT id FROM challenges WHERE text='Bästa dansmovet'")[0][0]
h = html(req(p, f"/r/{gA[1]}/photos"))
ok("Fotoutmaningar" in h and "Bästa dansmovet" in h and f'value="{chid}"' in h, "fotoutmaningar visas på uppladdningssidan")
body, hd = multipart({"challenge": str(chid)}, [("photos", ("p.jpg", raw, "image/jpeg"))])
req(p, f"/r/{gA[1]}/photos", raw=body, headers=hd)
ok(q("SELECT challenge_id FROM photos ORDER BY id DESC LIMIT 1")[0][0] == chid, "fotoutmaning sparas med bilden")
body, hd = multipart({"challenge": "99999"}, [("photos", ("p.jpg", raw, "image/jpeg"))])
req(p, f"/r/{gA[1]}/photos", raw=body, headers=hd)
ok(q("SELECT challenge_id FROM photos ORDER BY id DESC LIMIT 1")[0][0] is None, "okänd utmaning ignoreras")
DB.execute("UPDATE photos SET hidden = 0"); DB.commit()
r = req(a, "/photos/bildspel"); h = html(r)
ok(r[0] == 200 and "data-slideshow" in h and "<svg" in h and 'class="top"' not in h, "bildspel: helskärmssida med QR för uppladdning")
sj = json.loads(req(a, "/photos/bildspel.json")[2])
hidden_files = {x[0] for x in q("SELECT file FROM photos WHERE hidden=1")}
ok(sj["photos"] and all(p["src"].startswith("/photos/img/") for p in sj["photos"])
   and not any(p["src"].rsplit("/", 1)[1] in hidden_files for p in sj["photos"]), "bildspel: bara synliga bilder")
ok(req(client(), "/photos/bildspel.json", follow=False)[0] == 303, "bildspel kräver inloggning")
ok(any(p_["caption"] == "Bästa dansmovet" for p_ in sj["photos"]), "bildspel: utmaningen följer med som bildtext")
ok("🎯 Bästa dansmovet" in html(req(a, "/photos")), "fotoutmaning syns i admin")

# gästbok
r = req(client(), f"/p/{ptok}/halsning", {"name": "Moster Berit", "greeting": "  Grattis <3  "})
ok("Tack för hälsningen" in html(r), "gästbok: hälsning via QR-sidan")
req(p, f"/r/{gA[1]}/halsning", {"name": "Någon annan", "greeting": "Vi älskar er!"})
gb = q("SELECT name, text, hidden FROM greetings ORDER BY id")
ok([tuple(x) for x in gb] == [("Moster Berit", "Grattis <3", 0), ("Familjen Andersson", "Vi älskar er!", 0)],
   "gästbok: sparas (gästportalen med gästens namn)")
ok("Skriv en hälsning först" in html(req(client(), f"/p/{ptok}/halsning", {"greeting": "   "}))
   and "högst 280" in html(req(client(), f"/p/{ptok}/halsning", {"greeting": "x" * 281})), "gästbok: tom och för lång nekas")
ok(req(client(), f"/p/{'y' * 24}/halsning", {"greeting": "hej"})[0] == 404, "gästbok: fel token 404")
sj = json.loads(req(a, "/photos/bildspel.json")[2])
ok({"name": "Moster Berit", "text": "Grattis <3"} in sj["greetings"], "gästbok: hälsningen visas i bildspelet")
gid1 = q("SELECT id FROM greetings ORDER BY id LIMIT 1")[0][0]
ok(req(a, f"/photos/halsning/{gid1}", {"action": "toggle"})[0] == 403, "gästbok: godkänna kräver CSRF")
req(a, f"/photos/halsning/{gid1}", {"csrf": c, "action": "toggle"})
sj = json.loads(req(a, "/photos/bildspel.json")[2])
ok(sj["greetings"] == [{"name": "Familjen Andersson", "text": "Vi älskar er!"}], "gästbok: dold hälsning syns inte i bildspelet")
ok("Grattis &lt;3" in html(req(a, "/photos")), "gästbok: escapas i adminvyn")
req(a, f"/photos/halsning/{gid1}", {"csrf": c, "action": "delete"})
ok(not q("SELECT 1 FROM greetings WHERE id=?", gid1), "gästbok: ta bort")
# tidskapsel
ok("Tidskapseln" in html(req(client(), f"/p/{ptok}")) and "/tidskapsel" in html(req(p, f"/r/{gA[1]}")), "tidskapsel: på bildsidan och som flik i gästportalen")
r = req(p, f"/r/{gA[1]}/tidskapsel", {"letter": "Kära ni,\nhoppas första året blev fint! <3"})
ok("Brevet ligger i tidskapseln" in html(r) and "lagt 1 brev" in html(r), "tidskapsel: brev från gästportalen")
req(client(), f"/p/{ptok}/tidskapsel", {"name": "Moster Berit", "letter": "Hemligt brev"})
ok(tuple(q("SELECT name, text FROM capsule ORDER BY id")[0]) == ("Familjen Andersson", "Kära ni,\nhoppas första året blev fint! <3")
   and q("SELECT COUNT(*) FROM capsule")[0][0] == 2, "tidskapsel: sparas med gästens namn, även via QR-sidan")
h = html(req(a, "/mail"))
ok("2 brev väntar" in h and "Hemligt brev" not in h and "hoppas första" not in h, "tidskapsel: brudparet ser bara antalet")
ok("högst 2000" in html(req(p, f"/r/{gA[1]}/tidskapsel", {"letter": "x" * 2001})), "tidskapsel: för långt brev nekas")
ok(req(client(), f"/p/{'z' * 24}/tidskapsel", {"letter": "hej"})[0] == 404, "tidskapsel: fel token 404")
for i in range(12): r = req(client(), f"/p/{ptok}/halsning", {"greeting": f"spam {i}"})
ok("För många hälsningar" in html(r), "gästbok: rate limit per IP")
ok(req(client(), f"/r/{gA[1]}/photos?ok=%C2%B2")[0] == 200 and req(client(), f"/p/{ptok}?ok=" + "9" * 5000)[0] == 200,
   "konstigt ?ok= ger ingen krasch")
s2 = html(req(a, "/settings"))
form = {"csrf": c, "couple_names": "Anna & Erik", "wedding_date": "2027-06-12", "wedding_time": "14:00", "venue": "Ulriksdals slott",
        "rsvp_deadline": "2027-04-01", "photos_enabled": "on", "gallery_public": "on", "photo_moderation": "on", "photo_quota_mb": "500", "capsule_enabled": "on",
        "invite_subject": "Inbjudan {brudpar} {__class__}", "invite_body": "Hej {namn}! {länk} {datum} {0.__class__}",
        "reminder_subject": "Påminnelse", "reminder_body": "Svara {länk}"}
req(a, "/settings", form)
ok(req(client(), f"/p/{ptok}/img/{f['file']}")[0] == 200, "galleri på → bild publik")
body, hd = multipart({}, [("photos", ("p.jpg", raw, "image/jpeg"))])
req(client(), f"/p/{ptok}", raw=body, headers=hd)
newest = q("SELECT file, hidden FROM photos ORDER BY id DESC LIMIT 1")[0]
ok(newest["hidden"] == 1 and req(client(), f"/p/{ptok}/img/{newest['file']}")[0] == 404, "granskning: ny bild dold tills godkänd")
r = req(a, "/photos/all.zip"); ok(r[0] == 200 and r[2][:2] == b"PK", "ladda ner alla som zip")
ok("<svg" in html(req(a, "/photos/cards?n=4")), "bordskort med QR")
big = b"x" * (130 * 1024 * 1024)
try:
    rq = urllib.request.Request(B + f"/p/{ptok}", data=big[:1], headers={"Content-Length": str(len(big)), "Content-Type": "multipart/form-data; boundary=x"})
    r = urllib.request.urlopen(rq); ok(False, "för stor uppladdning")
except urllib.error.HTTPError as e: ok(e.code == 413, "uppladdning över 120 MB → 413")
except Exception as e: ok(True, f"uppladdning över 120 MB avbryts ({type(e).__name__})")

# ---------------------------------------------------------------- e-post
r = req(a, "/mail"); h = html(r); ok("Bara nya (2)" in h, "utskickssida räknar gäster med e-post")
req(a, "/mail/test", {"csrf": c, "to": "test@example.se"})
r = req(a, "/mail/send", {"csrf": c, "kind": "invite", "scope": "new"}); ok("Kryssa i" in html(r), "utskick kräver bekräftelse")
req(a, "/mail/send", {"csrf": c, "kind": "invite", "scope": "new", "confirm": "on"})
time.sleep(2)
mail = read_mail()
ok(f"/r/{gA[1]}" in mail and f"/r/{gB[1]}" in mail, "inbjudan med personliga länkar skickad")
ok("__class__" in mail and "<class" not in mail, "mallar kan inte läsa interna objekt")
ok(q("SELECT COUNT(*) FROM guests WHERE invite_sent_at IS NOT NULL")[0][0] == 2, "invite_sent_at sparas")
open(S + "/mail.txt", "w").close()
req(a, "/mail/send", {"csrf": c, "kind": "reminder", "confirm": "on"}); time.sleep(1.5)
mail = read_mail()
ok(f"/r/{gB[1]}" in mail and f"/r/{gA[1]}" not in mail, "påminnelse bara till dem som inte svarat")
r = req(a, "/mail/test", {"csrf": c, "to": "x@example.se\r\nBcc: evil@example.se"}); ok(r[0] == 400, "header-injektion i mottagare nekas")

# ---------------------------------------------------------------- API (Hemmahub)
ok(req(client(), "/api/v1/countdown")[0] == 401, "API utan nyckel → 401")
ok(req(client(), "/api/v1/countdown", headers={"Authorization": "Bearer wp_" + "a" * 43})[0] == 401, "API med fel nyckel → 401")
r = req(a, "/api-keys", {"csrf": c, "name": "Hemmahub", "scope_countdown": "on"}); key = re.search(r'id="newkey" value="(wp_[^"]+)"', html(r)).group(1)
r = req(client(), "/api/v1/countdown", headers={"Authorization": f"Bearer {key}"}); j = json.loads(r[2])
ok(r[0] == 200 and j["date"] == "2027-06-12" and j["days_left"] > 0 and j["status"] == "upcoming" and "stats" not in j, f"nedräkning: {j['label']}")
ok(j["seconds_left"] and j["couple"] == "Anna & Erik", "sekunder kvar + brudpar")
ok(req(client(), "/api/v1/countdown", headers={"X-API-Key": key})[0] == 200, "X-API-Key-header fungerar")
ok(req(client(), f"/api/v1/countdown?key={key}")[0] == 401, "nyckel i URL accepteras inte")
r = req(client(), "/api/v1/countdown", headers={"X-API-Key": key, "Origin": "http://hemmahub.lan:3000"})
ok(r[1].get("Access-Control-Allow-Origin") == "http://hemmahub.lan:3000", "CORS för Hemmahub")
r = req(client(), "/api/v1/countdown", headers={"X-API-Key": key, "Origin": "https://evil.example"})
ok(r[1].get("Access-Control-Allow-Origin") is None, "CORS nekas för okänd origin")
r = req(client(), "/api/v1/countdown", method="OPTIONS", headers={"Origin": "http://hemmahub.lan:3000"}); ok(r[0] == 204, "CORS preflight")
r = req(a, "/api-keys", {"csrf": c, "name": "Stats", "scope_countdown": "on", "scope_stats": "on"}); key2 = re.search(r'id="newkey" value="(wp_[^"]+)"', html(r)).group(1)
j = json.loads(req(client(), "/api/v1/countdown", headers={"X-API-Key": key2})[2])
ok(j["stats"]["guests"]["attending"] == 3 and "Andersson" not in json.dumps(j), "statistik utan persondata")
ok("tasks" not in j, "att göra-listan kräver egen behörighet")
r = req(a, "/api-keys", {"csrf": c, "name": "Lista", "scope_countdown": "on", "scope_tasks": "on"}); key3 = re.search(r'id="newkey" value="(wp_[^"]+)"', html(r)).group(1)
j = json.loads(req(client(), "/api/v1/countdown", headers={"X-API-Key": key3})[2])
open_n = q("SELECT COUNT(*) FROM tasks WHERE done=0")[0][0]
ok(isinstance(j.get("tasks"), list) and len(j["tasks"]) == min(open_n, 50) and "stats" not in j, "att göra-listan med bara tasks-behörighet")
ok(all(set(t) == {"id", "title", "period", "due_date", "assignee", "overdue"} for t in j["tasks"]), "att göra-listan har rätt fält")
ok(key not in html(req(a, "/api-keys")), "nyckeln visas bara en gång")
ok(q("SELECT key_hash FROM api_keys LIMIT 1")[0][0] != key, "nyckeln lagras hashad")
kid = q("SELECT id FROM api_keys WHERE name='Hemmahub'")[0][0]
req(a, "/api-keys", {"csrf": c, "action": "delete", "id": kid})
ok(req(client(), "/api/v1/countdown", headers={"X-API-Key": key})[0] == 401, "återkallad nyckel → 401")

# ---------------------------------------------------------------- roller
req(a, "/users", {"csrf": c, "username": "toast", "password": "Toastmaster-2027!", "role": "viewer"})
v = client(); r = req(v, "/login", {"username": "toast", "password": "Toastmaster-2027!"}); c2 = csrf(html(r))
req(v, "/account/password", {"csrf": c2, "current": "Toastmaster-2027!", "new": "En-helt-annan-fras-99", "new2": "En-helt-annan-fras-99"})
ok(req(v, "/m/speeches")[0] == 200, "läsare (toastmaster) ser talarlistan")
ok(req(v, "/dagen")[0] == 200 and req(client(), "/dagen", follow=False)[0] == 303, "läsare ser dagen, utloggad gör det inte")
req(a, "/m/speeches/new", {"csrf": c, "speaker": "Morbror Sten", "part": "Under varmrätten", "order_no": "1", "minutes": "4", "status": "Bekräftad"})
sid = q("SELECT id FROM speeches WHERE speaker='Morbror Sten'")[0][0]
ok("data-timer-start=\"4\"" in html(req(v, "/dagen")), "dagen: timer per tal")
req(v, f"/dagen/tal/{sid}", {"csrf": c2})
ok(q("SELECT status FROM speeches WHERE id=?", sid)[0][0] == "Hållen", "dagen: toastmastern (läsare) bockar av ett tal")
ok("1 av" in html(req(v, "/dagen")) and "↺ Ångra" in html(req(v, "/dagen")), "dagen: hållna tal räknas och kan ångras")
req(v, f"/dagen/tal/{sid}", {"csrf": c2})
ok(q("SELECT status FROM speeches WHERE id=?", sid)[0][0] == "Bekräftad", "dagen: ångra hållet tal")
ok(req(v, f"/dagen/tal/{sid}", {"csrf": "fel"})[0] == 403 and req(client(), f"/dagen/tal/{sid}", {"csrf": c2}, follow=False)[0] == 303,
   "dagen: avbockning kräver CSRF och inloggning")
DB.execute("UPDATE speeches SET status='Struken' WHERE id=?", (sid,)); DB.commit()
ok(req(v, f"/dagen/tal/{sid}", {"csrf": c2})[0] == 404, "dagen: strukna tal kan inte bockas av")
h = html(req(v, "/dagen"))
ok('rel="manifest"' in h and "apple-touch-icon" in h, "hemskärm: manifest och ikon länkas")
r = req(client(), "/static/manifest.json")
ok(r[0] == 200 and json.loads(r[2])["start_url"] == "/dagen", "hemskärm: manifestet öppnar Dagen")
ok(req(v, "/api-keys")[0] == 403 and req(v, "/mail/send", {"csrf": c2, "kind": "invite", "confirm": "on"})[0] == 403, "läsare når inte API-nycklar/utskick")
ok(req(v, "/seating/assign", raw=b"{}", headers={"Content-Type": "application/json", "X-CSRF-Token": c2})[0] == 403, "läsare kan inte flytta gäster")
ok('draggable' not in html(req(v, "/seating")), "läsare ser placering utan dra-funktion")
ok(req(v, "/seating/forslag", {"csrf": c2})[0] == 403 and req(a, "/seating/forslag", {"csrf": "x"})[0] == 403,
   "placeringsförslag kräver skrivbehörighet och CSRF")
before = q("SELECT id, table_id FROM guests WHERE table_id IS NOT NULL")
r = req(a, "/seating/forslag", {"csrf": c})
ok(r[0] == 200 and "hushåll placerades" in html(r) and all(q("SELECT table_id FROM guests WHERE id=?", g)[0][0] == t for g, t in before),
   "placeringsförslag: redan placerade flyttas inte")
ok(req(a, "/seating?placerade=" + "9" * 5000)[0] == 200, "placering: konstiga parametrar ger ingen krasch")
ok(req(v, f"/m/guests/{gA[0]}/people", {"csrf": c2, "name_1": "X", "coming_1": "on"})[0] == 403, "läsare kan inte ändra personer")
ok(req(v, f"/m/questions/{q_ride}", {"csrf": c2, "label": "x", "kind": "text"})[0] == 403, "OSA-frågor: läsare kan inte ändra frågorna")
ok(req(v, "/rapport/svar")[0] == 200, "läsare ser svaren på OSA-frågorna")
_gid = q("SELECT id FROM greetings ORDER BY id DESC LIMIT 1")[0][0]
ok(req(v, f"/photos/halsning/{_gid}", {"csrf": c2, "action": "delete"})[0] == 403, "läsare kan inte ta bort hälsningar")
h = html(req(v, f"/m/guests/{gA[0]}"))
ok("rsvplink" not in h and gA[1] not in h and "Anders" in h, "läsare ser gästen men inte OSA-länken")
ok(gA[1] not in req(v, "/m/guests/export.csv")[2].decode("utf-8-sig"), "läsare får inte OSA-länkar i CSV-exporten")
ok(gA[1] in req(a, "/m/guests/export.csv")[2].decode("utf-8-sig"), "redigerare får OSA-länkar i CSV-exporten")
ok(all(req(v, u)[0] == 403 for u in ("/m/guests/qr", "/m/guests/qr.zip", f"/m/guests/{gA[0]}/qr.svg")),
   "läsare når inte OSA-kort och QR-koder")

# ---------------------------------------------------------------- mobilapparna /tm och /plan + rollen toastmaster
req(a, "/users", {"csrf": c, "username": "tmaster", "password": "Mikrofon-och-Glas-1", "role": "toastmaster"})
t = client(); r = req(t, "/login", {"username": "tmaster", "password": "Mikrofon-och-Glas-1"}); c3 = csrf(html(r))
req(t, "/account/password", {"csrf": c3, "current": "Mikrofon-och-Glas-1", "new": "Talare-Skål-Tårta-77", "new2": "Talare-Skål-Tårta-77"})
r = req(client(), "/tm/tal", follow=False)
ok(r[0] == 303 and r[1]["location"] == "/login?next=/tm/tal", "appar: utloggad skickas till inloggning med väg tillbaka")
r = req(client(), "/login?next=/tm/tal", {"username": "tmaster", "password": "Talare-Skål-Tårta-77", "next": "/tm/tal"}, follow=False)
ok(r[0] == 303 and r[1]["location"] == "/tm/tal", "appar: inloggning går tillbaka till appen")
r = req(client(), "/login", {"username": "tmaster", "password": "Talare-Skål-Tårta-77", "next": "https://evil.example/"}, follow=False)
ok(r[0] == 303 and r[1]["location"] == "/", "appar: next till annan sajt ignoreras")
h = html(req(t, "/tm"))
ok("manifest-tm.json" in h and "icon-tm-180.png" in h and "apple-mobile-web-app-capable" in h, "toastmasterappen: egen hemskärmsikon och manifest")
m = json.loads(req(client(), "/static/manifest-tm.json")[2]); m2 = json.loads(req(client(), "/static/manifest-plan.json")[2])
ok(m["start_url"] == "/tm" and m["scope"] == "/tm" and m2["start_url"] == "/plan", "manifesten öppnar rätt app")
ok(req(client(), m["icons"][0]["src"])[0] == 200 and req(client(), m2["icons"][1]["src"])[0] == 200, "appikonerna finns")
req(t, "/tm/tal/ny", {"csrf": c3, "speaker": "Kusin <Vera>", "part": "Under förrätten", "order_no": "5", "minutes": "3", "status": "Bekräftad"})
vera = q("SELECT id FROM speeches WHERE speaker='Kusin <Vera>'")
ok(bool(vera), "toastmaster lägger till tal i appen"); vera = vera[0][0]
req(t, "/tm/tal/ny", {"csrf": c3, "speaker": "Moster Ulla", "part": "Under förrätten", "order_no": "6", "minutes": "4", "status": "Bekräftad"})
ulla = q("SELECT id FROM speeches WHERE speaker='Moster Ulla'")[0][0]
h = html(req(t, "/tm/tal"))
ok("Kusin &lt;Vera&gt;" in h and "<Vera>" not in h and 'data-timer-start="3"' in h, "taltlistan: escapas och har timer")
req(t, f"/tm/tal/{ulla}/flytta", {"csrf": c3, "riktning": "upp"})
o = dict(q("SELECT id, order_no FROM speeches WHERE id IN (?, ?)", vera, ulla))
ok(o[ulla] < o[vera], "tal flyttas upp i ordningen")
ok(req(t, f"/tm/tal/{ulla}/flytta", {"csrf": "fel", "riktning": "ner"})[0] == 403, "flytta tal kräver CSRF")
r = req(t, f"/tm/tal/{vera}", {"csrf": c3, "speaker": "Kusin Vera", "part": "Under förrätten", "order_no": "5", "minutes": "abc", "status": "Bekräftad"})
ok(r[0] == 400, "tal: felaktigt formulär ger 400")
req(t, f"/tm/tal/{vera}", {"csrf": c3, "speaker": "Kusin Vera", "part": "Under förrätten", "order_no": "5", "minutes": "6", "status": "Bekräftad"})
ok(q("SELECT speaker, minutes FROM speeches WHERE id=?", vera)[0][:] == ("Kusin Vera", 6), "toastmaster ändrar ett tal")
h = html(req(t, "/tm"))
ok("Nästa tal" in h and "✓ Hållet" in h, "Nu-fliken visar nästa tal")
r = req(t, f"/tm/tal/{ulla}/hallen?fran=nu", {"csrf": c3}, follow=False)
ok(r[0] == 303 and r[1]["location"] == "/tm" and q("SELECT status FROM speeches WHERE id=?", ulla)[0][0] == "Hållen", "tal bockas av från Nu-fliken")
req(v, f"/tm/tal/{ulla}/hallen", {"csrf": c2})
ok(q("SELECT status FROM speeches WHERE id=?", ulla)[0][0] == "Bekräftad", "läsare får också bocka av tal i appen")
ok(req(v, f"/tm/tal/{ulla}", {"csrf": c2, "speaker": "x", "part": "Under förrätten", "minutes": "1", "status": "Bekräftad"})[0] == 403
   and req(v, f"/tm/tal/{ulla}/flytta", {"csrf": c2, "riktning": "upp"})[0] == 403, "läsare kan inte ändra eller flytta tal")
h = html(req(v, "/tm/tal")); ok("/flytta" not in h and "+ Nytt" not in h, "läsare ser inga ändringsknappar")
# programmet
_tl = [dict(x) for x in q("SELECT * FROM timeline")]
DB.execute("DELETE FROM timeline"); DB.executemany("INSERT INTO timeline (time, title) VALUES (?, ?)",
    [("15:00", "Vigsel"), ("18:00", "Middag"), ("23:50", "Tårta"), ("01:00", "Nattmacka")]); DB.commit()
mid = q("SELECT id FROM timeline WHERE title='Middag'")[0][0]
h = html(req(t, "/tm/program"))
ok(h.index("Tårta") < h.index("Nattmacka") and "/tm/program/forskjut" in h, "programmet i appen: natten sist + flytta-knappar")
req(t, "/tm/program/forskjut", {"csrf": c3, "fran": mid, "minuter": "15"})
ok(dict(q("SELECT title, time FROM timeline")) == {"Vigsel": "15:00", "Middag": "18:15", "Tårta": "00:05", "Nattmacka": "01:15"},
   "skjut programmet: punkten och allt efter flyttas, även över midnatt")
req(t, "/tm/program/forskjut", {"csrf": c3, "fran": mid, "minuter": "-15"})
ok(q("SELECT time FROM timeline WHERE title='Tårta'")[0][0] == "23:50", "och tillbaka igen")
ok(req(t, "/tm/program/forskjut", {"csrf": c3, "fran": mid, "minuter": "999"})[0] == 400
   and req(t, "/tm/program/forskjut", {"csrf": c3, "fran": "x", "minuter": "5"})[0] == 400
   and req(t, "/tm/program/forskjut", {"csrf": c3, "fran": "999999", "minuter": "5"})[0] == 404, "skjut programmet: rimliga värden krävs")
ok(req(v, "/tm/program/forskjut", {"csrf": c2, "fran": mid, "minuter": "5"})[0] == 403
   and req(t, "/tm/program/forskjut", {"csrf": "fel", "fran": mid, "minuter": "5"})[0] == 403, "skjut programmet: roll och CSRF")
req(t, "/plan/program/ny", {"csrf": c3, "time": "21:00", "title": "Första dansen"})
dans = q("SELECT id FROM timeline WHERE title='Första dansen'")
ok(bool(dans), "ny programpunkt från appen"); dans = dans[0][0]
req(t, f"/plan/program/{dans}", {"csrf": c3, "time": "21:30", "title": "Första dansen"})
ok(q("SELECT time FROM timeline WHERE id=?", dans)[0][0] == "21:30", "programpunkt ändras i appen")
req(t, f"/plan/program/{dans}/ta-bort", {"csrf": c3})
ok(not q("SELECT id FROM timeline WHERE id=?", dans), "programpunkt tas bort i appen")
DB.execute("DELETE FROM timeline")  # tillbaka till körschemat som senare tester räknar med
for x in _tl: DB.execute(f"INSERT INTO timeline ({', '.join(x)}) VALUES ({', '.join('?' * len(x))})", list(x.values()))
DB.commit()
# toastmastern når inget annat
ok(req(t, "/m/guests/new", {"csrf": c3, "name": "X"})[0] == 403 and req(t, "/m/tasks/new", {"csrf": c3, "title": "X"})[0] == 403,
   "toastmaster kan inte ändra gäster eller att göra")
h = html(req(t, f"/m/guests/{gA[0]}"))
ok("rsvplink" not in h and gA[1] not in h, "toastmaster ser inte OSA-länkar")
ok(all(req(t, u)[0] == 403 for u in ("/m/guests/qr", "/users", "/backup")), "toastmaster når inte QR, användare eller kopior")
ok(req(t, "/m/speeches/new", {"csrf": c3, "speaker": "Via listan", "part": "Under förrätten", "minutes": "2", "status": "Bekräftad"})[0] == 200
   and bool(q("SELECT id FROM speeches WHERE speaker='Via listan'")), "toastmaster kan ändra tal även i vanliga listan")
# planeringsappen
r = req(t, "/plan/uppgift/ny", {"csrf": c3, "title": "Hack"}); ok(r[0] == 403, "toastmaster kan inte lägga till uppgifter")
h = html(req(t, "/plan")); ok("/plan/uppgift/ny" not in h and "manifest-plan.json" in h, "planeringsappen: läsläge för toastmaster")
req(a, "/plan/uppgift/ny", {"csrf": c, "title": "Köp <ringkuddar>", "due_date": "2026-01-01"})
tid = q("SELECT id FROM tasks WHERE title='Köp <ringkuddar>'")[0][0]
h = html(req(a, "/plan"))
ok("Köp &lt;ringkuddar&gt;" in h and "Försenade" in h, "planering: snabbtillägg, escapas, försenade grupperas")
req(a, "/plan/uppgift/ny", {"csrf": c, "title": "Utan datum", "period": "1–3 mån före"})
ok(bool(q("SELECT due_date FROM tasks WHERE title='Utan datum'")[0][0]), "planering: deadline räknas ut när datum saknas")
req(a, f"/plan/uppgift/{tid}/klar", {"csrf": c})
ok(q("SELECT done FROM tasks WHERE id=?", tid)[0][0] == 1 and "Köp &lt;ringkuddar&gt;" in html(req(a, "/plan/klart")), "planering: bocka av")
r = req(a, f"/plan/uppgift/{tid}/klar?fran=klart", {"csrf": c}, follow=False)
ok(r[1]["location"].startswith("/plan/klart") and q("SELECT done FROM tasks WHERE id=?", tid)[0][0] == 0, "planering: ångra från Klart")
req(a, f"/plan/uppgift/{tid}", {"csrf": c, "title": "Köp ringkuddar", "period": "1–3 mån före", "due_date": "2027-05-01", "assignee": "Louise"})
ok(tuple(q("SELECT title, assignee FROM tasks WHERE id=?", tid)[0]) == ("Köp ringkuddar", "Louise"), "planering: ändra uppgift")
ok(req(a, f"/plan/uppgift/{tid}/klar", {"csrf": "fel"})[0] == 403 and req(v, f"/plan/uppgift/{tid}/klar", {"csrf": c2})[0] == 403,
   "planering: avbockning kräver CSRF och skrivbehörighet")
ok(req(a, "/plan/uppgift/ny", {"csrf": c, "title": ""})[0] == 400, "planering: tom uppgift nekas")
req(a, f"/plan/uppgift/{tid}/ta-bort", {"csrf": c})
ok(not q("SELECT id FROM tasks WHERE id=?", tid), "planering: ta bort uppgift")
ok(req(a, "/plan/uppgift/999999")[0] == 404 and req(a, "/tm/tal/999999")[0] == 404, "appar: okända poster ger 404")

# ---------------------------------------------------------------- talarens länk, fusklapp, pärm
req(t, f"/tm/tal/{vera}", {"csrf": c3, "speaker": "Kusin Vera", "part": "Under förrätten", "order_no": "5", "minutes": "6",
                          "status": "Bekräftad", "pronunciation": "Ve-ra", "intro": "Brudens kusin <3 – sommarlov på Öland"})
h = html(req(t, f"/tm/tal/{vera}")); m = re.search(r'id="sharelink" value="[^"]*/t/([A-Za-z0-9_-]+)"', h)
ok(m is not None and q("SELECT token FROM speeches WHERE id=?", vera)[0][0] == m.group(1), "talarens länk visas för toastmastern")
vtok = m.group(1)
ok("sharelink" not in html(req(v, f"/tm/tal/{vera}")), "läsare ser inte talarens länk")
h = html(req(client(), f"/t/{vtok}"))
ok("Kusin Vera" in h and "under förrätten" in h and "nummer" in h, "talarens sida: när och i vilken ordning")
r = req(client(), f"/t/{vtok}", {"topic": "Minnen <från> Öland", "minutes": "4", "notes": "Mikrofon"})
ok(r[0] == 200 and tuple(q("SELECT topic, minutes, notes, status FROM speeches WHERE id=?", vera)[0]) == ("Minnen <från> Öland", 4, "Mikrofon", "Bekräftad"),
   "talaren ändrar ämne, längd och önskemål – men inte status")
ok("Minnen &lt;från&gt; Öland" in html(req(client(), f"/t/{vtok}")), "talarens sida escapas")
ok(req(client(), f"/t/{vtok}", {"topic": "x", "minutes": "45"})[0] == 400, "talaren kan inte boka 45 minuter")
ok(req(client(), "/t/" + "A" * 32)[0] == 404 and req(client(), "/t/kort")[0] == 404, "okänd talarlänk → 404")
h = html(req(t, "/tm/tal")); ok("Uttalas: Ve-ra" in h and "&lt;3" in h, "fusklapp och uttal i tallistan (escapat)")
DB.execute("UPDATE speeches SET status='Hållen' WHERE status NOT IN ('Struken','Hållen') AND id <> ?", (vera,)); DB.commit()
h = html(req(t, "/tm")); ok("Uttalas: <b>Ve-ra</b>" in h and "sommarlov på Öland" in h, "Nu-fliken visar fusklappen för nästa tal")
DB.execute("UPDATE speeches SET status='Bekräftad' WHERE status='Hållen'"); DB.commit()
h = html(req(v, "/tm/parm"))
ok(r_ := ("Toastmasterns pärm" in h and "Kusin Vera" in h and "Ve-ra" in h and "Placering" in h and "Kontakter" in h), "pärmen: program, tal, kontakter, placering")
ok(gA[1] not in h and "rsvp" not in h, "pärmen visar inga OSA-länkar")
ok(req(client(), "/tm/parm", follow=False)[0] == 303, "pärmen kräver inloggning")
DB.execute("UPDATE speeches SET status='Struken' WHERE id=?", (vera,)); DB.commit()
ok(req(client(), f"/t/{vtok}")[0] == 404, "struket tal: talarlänken slutar fungera")
DB.execute("UPDATE speeches SET status='Bekräftad' WHERE id=?", (vera,)); DB.commit()

# ---------------------------------------------------------------- apparna: tema, offline, service worker, push
h = html(req(t, "/tm"))
ok("theme.js" in h and "data-theme-toggle" in h and "data-offline-banner" in h and 'data-sw="/tm/sw.js"' in h, "appen: mörkt läge, offline-rad och service worker")
ok("data-offline-toggle" in h or "Alla tal" in h, "appen: avbockning kan köas offline")
r = req(t, "/tm/sw.js")
ok(r[0] == 200 and "javascript" in r[1]["Content-Type"] and r[1]["Service-Worker-Allowed"] == "/tm" and b"showNotification" in r[2],
   "service worker serveras under /tm med rätt scope")
ok(req(t, "/plan/sw.js")[1]["Service-Worker-Allowed"] == "/plan", "service worker för planeringsappen")
key = re.search(r'data-key="([A-Za-z0-9_-]+)"', h).group(1)
ok(len(base64.urlsafe_b64decode(key + "==")) == 65, "push: publik VAPID-nyckel i appen")
import base64 as _b64
from cryptography.hazmat.primitives.asymmetric import ec as _ec
from cryptography.hazmat.primitives import serialization as _ser
_k = _ec.generate_private_key(_ec.SECP256R1()).public_key().public_bytes(_ser.Encoding.X962, _ser.PublicFormat.UncompressedPoint)
SUB = {"endpoint": "https://web.push.apple.com/QTEST", "keys": {"p256dh": _b64.urlsafe_b64encode(_k).decode().rstrip("="),
       "auth": _b64.urlsafe_b64encode(b"0123456789abcdef").decode().rstrip("=")}}
JT = {"Content-Type": "application/json", "X-CSRF-Token": c3}
ok(req(t, "/tm/push", raw=json.dumps(SUB).encode(), headers=JT)[0] == 200
   and q("SELECT app FROM push_subs WHERE endpoint=?", SUB["endpoint"])[0][0] == "tm", "push: prenumeration sparas")
ok(req(t, "/tm/push", raw=json.dumps({**SUB, "endpoint": "https://169.254.169.254/latest"}).encode(), headers=JT)[0] == 400,
   "push: okänd push-tjänst nekas (ingen SSRF)")
ok(req(t, "/tm/push", raw=json.dumps({**SUB, "keys": {"p256dh": "kort", "auth": "x"}}).encode(), headers=JT)[0] == 400,
   "push: trasiga nycklar nekas")
ok(req(t, "/tm/push", raw=json.dumps(SUB).encode(), headers={**JT, "X-CSRF-Token": "fel"})[0] == 403
   and req(t, "/tm/push", {"csrf": c3})[0] == 415, "push: kräver CSRF-header och JSON")
ok(req(client(), "/tm/push", raw=json.dumps(SUB).encode(), headers=JT, follow=False)[0] in (303, 403), "push: kräver inloggning")
req(t, "/tm/push/av", raw=json.dumps({"endpoint": SUB["endpoint"]}).encode(), headers=JT)
ok(not q("SELECT 1 FROM push_subs WHERE endpoint=?", SUB["endpoint"]), "push: avprenumeration")

# ---------------------------------------------------------------- packlista
h = html(req(a, "/plan/packa")); ok("Ringarna" in h and "Nödkit" in h, "packlista: förslag finns från början")
req(a, "/plan/packa/ny", {"csrf": c, "title": "Kamera <laddad>", "category": "Festen"})
pk = q("SELECT id, category FROM packing WHERE title='Kamera <laddad>'")
ok(bool(pk) and pk[0][1] == "Festen" and "Kamera &lt;laddad&gt;" in html(req(a, "/plan/packa")), "packlista: lägg till (escapat)")
req(a, f"/plan/packa/{pk[0][0]}", {"csrf": c})
ok(q("SELECT done FROM packing WHERE id=?", pk[0][0])[0][0] == 1, "packlista: bocka av")
ok(req(t, f"/plan/packa/{pk[0][0]}", {"csrf": c3})[0] == 403 and req(a, f"/plan/packa/{pk[0][0]}", {"csrf": "x"})[0] == 403
   and req(a, "/plan/packa/ny", {"csrf": c, "title": "x", "category": "Påhittad"})[0] == 400, "packlista: roll, CSRF och giltig kategori")
ok(req(a, "/m/packing")[0] == 200 and "Packlista" in html(req(a, "/")), "packlistan finns också i menyn")

# ---------------------------------------------------------------- utgifter med kvitto
body, hd = multipart({"csrf": c, "item": "Handpenning <florist>", "actual": "1 500", "category": "Blommor & dekor", "paid": "on"},
                     [("receipt", ("kvitto.jpg", jpeg_with_gps(), "image/jpeg"))])
r = req(a, "/plan/utgifter", raw=body, headers=hd)
e = q("SELECT id, actual, paid, receipt, category FROM budget WHERE item='Handpenning <florist>'")
ok(r[0] == 200 and bool(e) and e[0]["actual"] == 1500 and e[0]["paid"] == 1 and bool(e[0]["receipt"]), "utgift sparas i budgeten med kvitto")
kv = open(f"{S}/data/receipts/{e[0]['receipt']}", "rb").read()
ok(b"SpionKamera" not in kv, "kvittot sparas utan EXIF/GPS")
r = req(v, f"/plan/kvitto/{e[0]['id']}"); ok(r[0] == 200 and r[1]["Content-Type"] == "image/jpeg", "kvittot visas för inloggade")
ok(req(client(), f"/plan/kvitto/{e[0]['id']}", follow=False)[0] == 303, "kvittot kräver inloggning")
ok("Handpenning &lt;florist&gt;" in html(req(a, "/plan/utgifter")), "utgiftslistan escapas")
body, hd = multipart({"csrf": c, "item": "Falsk", "actual": "10"}, [("receipt", ("x.jpg", b"<svg onload=alert(1)>", "image/jpeg"))])
r = req(a, "/plan/utgifter", raw=body, headers=hd); ok(r[0] == 400 and not q("SELECT 1 FROM budget WHERE item='Falsk'"), "falskt kvitto nekas")
body, hd = multipart({"csrf": c3, "item": "X", "actual": "10"}, [])
ok(req(t, "/plan/utgifter", raw=body, headers=hd)[0] == 403, "toastmaster kan inte lägga in utgifter")
body, hd = multipart({"csrf": "fel", "item": "X", "actual": "10"}, [])
ok(req(a, "/plan/utgifter", raw=body, headers=hd)[0] == 403, "utgift kräver CSRF")
req(a, f"/m/budget/{e[0]['id']}/delete", {"csrf": c})
ok(not os.path.exists(f"{S}/data/receipts/{e[0]['receipt']}"), "kvittot raderas med budgetposten")

# ---------------------------------------------------------------- kalender från planeringsappen
r = req(a, "/plan/kalender", {"csrf": c}); h = html(r)
m = re.search(r'href="webcal://[^"]+/cal/([A-Za-z0-9_-]+)\.ics"', h)
ok(m is not None, "kalender: webcal-länk för iPhone")
r = req(client(), f"/cal/{m.group(1)}.ics"); ok(r[0] == 200 and b"BEGIN:VCALENDAR" in r[2], "kalender: länken fungerar")
ok(req(a, "/plan/kalender", {"csrf": "x"})[0] == 403, "kalender: kräver CSRF")

# ---------------------------------------------------------------- bord, samåkning och talarlänk i gästportalen
gR = add_guest("Rally-Rut", 2); gS = add_guest("Skjuts-Sven", 1); gT = add_guest("Taxi-Tove", 1)
req(a, "/settings", {**SET, "show_tables": "on", "rideshare_enabled": "on"})
YES1 = {"answer": "yes", "name_1": "X", "coming_1": "on"}
r = req(client(), f"/r/{gR[1]}", {**YES1, "name_1": "Rut", "name_2": "Rolf", "coming_2": "on", "ride": "har", "ride_seats": "2", "ride_from": "Uppsala"})
ok(tuple(q("SELECT ride, ride_seats, ride_from FROM guests WHERE id=?", gR[0])[0]) == ("har", 2, "Uppsala"), "OSA: har plats i bilen")
req(client(), f"/r/{gS[1]}", {**YES1, "name_1": "Sven", "ride": "behover", "ride_from": "uppsala"})
req(client(), f"/r/{gT[1]}", {**YES1, "name_1": "Tove", "ride": "behover", "ride_from": "Lund"})
ok(req(client(), f"/r/{gT[1]}", {**YES1, "ride": "har", "ride_seats": "0"})[0] == 400, "OSA: bil utan lediga platser nekas")
ok(req(client(), f"/r/{gT[1]}", {**YES1, "ride": "flyg"})[0] == 400, "OSA: okänt samåkningsval nekas")
h = html(req(a, "/samakning")); ok("Rally-Rut" in h and "Skjuts-Sven" in h and "Spara förslaget" in h, "samåkning: översikt och förslag")
req(a, "/samakning/forslag", {"csrf": c})
ok(q("SELECT ride_with_id FROM guests WHERE id=?", gS[0])[0][0] == gR[0] and q("SELECT ride_with_id FROM guests WHERE id=?", gT[0])[0][0] == gR[0],
   "samåkning: förslaget sparas (två lediga platser)")
ok("Ni åker med <strong>Rally-Rut</strong>" in html(req(client(), f"/r/{gS[1]}/info")), "gästportalen: vem man åker med")
ok("Skjuts-Sven" in html(req(client(), f"/r/{gR[1]}")), "gästportalen: vilka som är med i bilen")
req(a, "/samakning/koppla", {"csrf": c, "guest": gT[0], "driver": ""})
ok(q("SELECT ride_with_id FROM guests WHERE id=?", gT[0])[0][0] is None, "samåkning: koppla loss för hand")
ok(req(v, "/samakning")[0] == 200 and req(v, "/samakning/forslag", {"csrf": c2})[0] == 403
   and req(t, "/samakning/koppla", {"csrf": c3, "guest": gT[0], "driver": gR[0]})[0] == 403
   and req(a, "/samakning/koppla", {"csrf": "x", "guest": gT[0], "driver": gR[0]})[0] == 403, "samåkning: roll och CSRF")
ok(req(a, "/samakning/koppla", {"csrf": c, "guest": gA[0], "driver": gR[0]})[0] == 404, "samåkning: bara gäster som behöver skjuts")
req(client(), f"/r/{gS[1]}", {**YES1, "name_1": "Sven", "ride": ""})
ok(q("SELECT ride_with_id FROM guests WHERE id=?", gS[0])[0][0] is None, "samåkning: kopplingen tas bort när gästen inte behöver skjuts")
tb = DB.execute("INSERT INTO tables (name, seats, shape, sort_no) VALUES ('Rosenbordet', 8, 'Runt', 9)").lastrowid
DB.execute("UPDATE guests SET table_id=? WHERE id IN (?, ?)", (tb, gR[0], gS[0])); DB.commit()
h = html(req(client(), f"/r/{gR[1]}"))
tname = "Rosenbordet"
ok("Ditt bord" in h and tname in h and "Sven" in h, "gästportalen: bordet och bordsgrannarna")
req(a, "/settings", SET)
ok("Ditt bord" not in html(req(client(), f"/r/{gR[1]}")) and "Samåkning" not in html(req(client(), f"/r/{gT[1]}")),
   "bord och samåkning syns bara när det är påslaget")
req(client(), f"/r/{gT[1]}", {**YES1, "name_1": "Tove", "speech": "on"})
h = html(req(client(), f"/r/{gT[1]}"))
m = re.search(r'href="/t/([A-Za-z0-9_-]+)"', h)
ok(m is not None and q("SELECT guest_id FROM speeches WHERE token=?", m.group(1))[0][0] == gT[0], "gästportalen: länk till det egna talet")

# ---------------------------------------------------------------- öppnad-status och kartlänk
_req = req
def req(op, path, data=None, follow=True, headers=None, raw=None, method=None):  # egen IP: delar inte spärrar med resten av sviten
    return _req(op, path, data, follow, {"X-Forwarded-For": "10.9.9.9", **(headers or {})}, raw, method)
gO = add_guest("Oöppnad Olle", 1)
ok(q("SELECT opened_at FROM guests WHERE id=?", gO[0])[0][0] is None and "ej öppnat" in html(req(a, "/m/guests?f=unopened")),
   "öppnad: ny gäst har inte öppnat länken")
req(a, f"/r/{gO[1]}")
ok(q("SELECT opened_at FROM guests WHERE id=?", gO[0])[0][0] is None, "öppnad: er egen förhandstitt som inloggad räknas inte")
req(client(), f"/r/{gO[1]}")
ok(q("SELECT opened_at FROM guests WHERE id=?", gO[0])[0][0] is not None, "öppnad: gästens första besök sparas")
h1, h2 = html(req(a, "/m/guests?f=opened")), html(req(a, "/m/guests?f=unopened"))
ok("Oöppnad Olle" in h1 and "Oöppnad Olle" not in h2, "öppnad: filter för öppnat men ej svarat")
ok("Öppnade länken första gången" in html(req(a, f"/m/guests/{gO[0]}")), "öppnad: syns på gästen")
req(a, "/settings", {**SET, "venue_lat": "59.365", "venue_lon": "18.013"})
h = html(req(client(), f"/r/{gO[1]}/info"))
ok("https://maps.apple.com/?ll=59.365,18.013" in h and "google.com/maps/search/?api=1&amp;query=59.365,18.013" in h, "kartlänkar med koordinater")
req(a, "/settings", SET)
ok("https://maps.apple.com/?q=Ulriksdals%20slott%2C%20Slottsv%C3%A4gen%201" in html(req(client(), f"/r/{gO[1]}/info")), "kartlänk med adress när koordinater saknas")

# ---------------------------------------------------------------- leverantör: delat körschema, dokument, betalningar
req(a, "/m/vendors/new", {"csrf": c, "name": "DJ <Disco>", "category": "Musik & underhållning", "status": "Bokad"})
req(a, "/m/vendors/new", {"csrf": c, "name": "Fotograf Fia", "category": "Foto & film", "status": "Bokad"})
dj = q("SELECT id FROM vendors WHERE name='DJ <Disco>'")[0][0]; fia = q("SELECT id FROM vendors WHERE name='Fotograf Fia'")[0][0]
req(a, "/m/timeline/new", {"csrf": c, "time": "21:15", "title": "Första dansen", "vendor_id": dj, "notes": "Låt: <Hemlig> vals"})
req(a, "/m/timeline/new", {"csrf": c, "time": "16:10", "title": "Gruppfoto", "vendor_id": fia, "notes": "Fotolista hos Fia"})
ok("sharelink" not in html(req(a, f"/m/vendors/{dj}")), "delat körschema: ingen länk förrän den skapas")
req(a, f"/m/vendors/{dj}/dela", {"csrf": c, "action": "create"})
m = re.search(r'id="sharelink" value="[^"]*/v/([A-Za-z0-9_-]+)"', html(req(a, f"/m/vendors/{dj}")))
ok(m is not None, "delat körschema: länk skapas"); vtok2 = m.group(1)
h = html(req(client(), f"/v/{vtok2}"))
ok("DJ &lt;Disco&gt;" in h and "Första dansen" in h and "Gruppfoto" in h and "Låt: &lt;Hemlig&gt; vals" in h and "Fotolista hos Fia" not in h,
   "delat körschema: hela programmet, men bara egna anteckningar (escapat)")
ok(gA[1] not in h and "Andersson" not in h, "delat körschema: inga gästuppgifter")
ok("sharelink" not in html(req(v, f"/m/vendors/{dj}")) and req(v, f"/m/vendors/{dj}/dela", {"csrf": c2, "action": "create"})[0] == 403
   and req(a, f"/m/vendors/{dj}/dela", {"csrf": "x", "action": "create"})[0] == 403, "delat körschema: läsare ser inte länken; roll och CSRF")
ok(req(client(), "/v/" + "B" * 32)[0] == 404 and req(client(), "/v/x")[0] == 404, "delat körschema: okänd länk → 404")
req(a, f"/m/vendors/{dj}/dela", {"csrf": c, "action": "revoke"})
ok(req(client(), f"/v/{vtok2}")[0] == 404, "delat körschema: återkallad länk slutar fungera")
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
body, hd = multipart({"csrf": c}, [("doc", ("Avtal <DJ>.pdf", PDF, "application/pdf"))])
req(a, f"/m/vendors/{dj}/dokument", raw=body, headers=hd)
d = q("SELECT id, name, file FROM vendor_docs WHERE vendor_id=?", dj)
ok(len(d) == 1 and d[0]["name"] == "Avtal <DJ>.pdf" and re.fullmatch(r"[0-9a-f]{32}\.pdf", d[0]["file"]) is not None, "dokument: PDF sparas med slumpat filnamn")
ok("Avtal &lt;DJ&gt;.pdf" in html(req(a, f"/m/vendors/{dj}")), "dokument: namnet escapas")
r = req(v, f"/dokument/{d[0]['id']}")
ok(r[0] == 200 and r[2] == PDF and r[1]["Content-Type"] == "application/pdf" and r[1]["Content-Disposition"].startswith("attachment"),
   "dokument: laddas ner som bilaga av inloggade")
ok(req(client(), f"/dokument/{d[0]['id']}", follow=False)[0] == 303, "dokument: kräver inloggning")
body, hd = multipart({"csrf": c}, [("doc", ("virus.pdf", b"<html><script>alert(1)</script>", "application/pdf"))])
r = req(a, f"/m/vendors/{dj}/dokument", raw=body, headers=hd)
ok("Bara PDF-filer" in html(r) and len(q("SELECT id FROM vendor_docs WHERE vendor_id=?", dj)) == 1, "dokument: annat än PDF nekas")
body, hd = multipart({"csrf": c2}, [("doc", ("x.pdf", PDF, "application/pdf"))])
ok(req(v, f"/m/vendors/{dj}/dokument", raw=body, headers=hd)[0] == 403, "dokument: läsare kan inte ladda upp")
body, hd = multipart({"csrf": "fel"}, [("doc", ("x.pdf", PDF, "application/pdf"))])
ok(req(a, f"/m/vendors/{dj}/dokument", raw=body, headers=hd)[0] == 403 and req(v, f"/dokument/{d[0]['id']}/ta-bort", {"csrf": c2})[0] == 403,
   "dokument: CSRF och roll")
req(a, "/m/payments/new", {"csrf": c, "label": "Handpenning", "vendor_id": dj, "amount": "2000", "due_date": "2026-01-15", "paid": "on"})
req(a, "/m/payments/new", {"csrf": c, "label": "Slutbetalning <DJ>", "vendor_id": dj, "amount": "6000", "due_date": "2027-06-01"})
req(a, "/m/payments/new", {"csrf": c, "label": "Fotopaket", "vendor_id": fia, "amount": "15000", "due_date": "2020-01-01"})
h = html(req(a, "/betalningar"))
ok("21 000 kr" in h.replace("\xa0", " ") and "juni 2027" in h and "Slutbetalning &lt;DJ&gt;" in h and "Foto &amp; film" in h,
   "betalningsplan: kvar att betala, per månad och per kategori")
slut = q("SELECT id FROM payments WHERE label='Slutbetalning <DJ>'")[0][0]
req(a, f"/betalningar/{slut}/betald", {"csrf": c})
ok(q("SELECT paid FROM payments WHERE id=?", slut)[0][0] == 1, "betalningsplan: markera betald")
ok(req(v, f"/betalningar/{slut}/betald", {"csrf": c2})[0] == 403 and req(a, f"/betalningar/{slut}/betald", {"csrf": "x"})[0] == 403
   and req(v, "/betalningar")[0] == 200, "betalningsplan: läsare ser men ändrar inte; CSRF")
ok("Handpenning" in html(req(a, f"/m/vendors/{dj}")) and "Fotopaket" in html(req(a, "/m/payments?f=open")), "betalningar syns på leverantören och i listan")
req(a, f"/m/vendors/{dj}/delete", {"csrf": c})
ok(not os.path.exists(f"{S}/data/docs/{d[0]['file']}") and not q("SELECT 1 FROM vendor_docs WHERE vendor_id=?", dj)
   and q("SELECT vendor_id FROM payments WHERE id=?", slut)[0][0] is None, "leverantör tas bort: dokumenten raderas, betalningarna kopplas loss")
DB.execute("DELETE FROM timeline WHERE title IN ('Första dansen', 'Gruppfoto')"); DB.commit()

# ---------------------------------------------------------------- quiz och minnesbok
req(t, "/m/quiz/new", {"csrf": c3, "question": "Var träffades <vi>?", "options": "På jobbet\nPå en fest\nPå tåget", "correct": "2", "enabled": "on", "sort_no": "1"})
req(t, "/m/quiz/new", {"csrf": c3, "question": "Vem friade?", "options": "Louise\nAnton", "correct": "1", "enabled": "on", "sort_no": "2"})
req(t, "/m/quiz/new", {"csrf": c3, "question": "Trasig fråga", "options": "Bara ett", "correct": "5", "enabled": "on", "sort_no": "3"})
qs = [x[0] for x in q("SELECT id FROM quiz ORDER BY sort_no")]
ok(len(qs) == 3, "quiz: toastmastern lägger in frågor")
ok(req(v, "/m/quiz/new", {"csrf": c2, "question": "x", "options": "a\nb", "correct": "1"})[0] == 403, "quiz: läsare kan inte ändra frågorna")
h = html(req(client(), f"/p/{ptok}/quiz")); ok("inte öppet" in h and "Var träffades" not in h, "quiz: stängt från början")
ok(req(client(), f"/p/{ptok}/quiz", {"name": "X", f"q_{qs[0]}": "2", f"q_{qs[1]}": "1"})[0] == 403, "quiz: svar nekas när det är stängt")
ok(req(v, "/quiz", {"csrf": c2, "action": "open"})[0] == 403 and req(t, "/quiz", {"csrf": "x", "action": "open"})[0] == 403, "quiz: öppna kräver roll och CSRF")
req(t, "/quiz", {"csrf": c3, "action": "open"})
h = html(req(client(), f"/p/{ptok}/quiz"))
ok("Var träffades &lt;vi&gt;?" in h and "Vem friade?" in h and "Trasig fråga" not in h, "quiz: öppet – frågorna visas (escapat), trasig fråga hoppas över")
ok("Starta quizet" in html(req(client(), f"/p/{ptok}")), "quiz: länk på bordens QR-sida")
r = req(client(), f"/p/{ptok}/quiz", {"name": "Bord <3>", f"q_{qs[0]}": "2", f"q_{qs[1]}": "2"})
ok("1 av 2 rätt" in html(r) and "På en fest" not in html(r), "quiz: resultat utan att facit avslöjas")
req(client(), f"/r/{gA[1]}/quiz", {"name": "Anderssons", f"q_{qs[0]}": "2", f"q_{qs[1]}": "1"})
req(client(), f"/p/{ptok}/quiz", {"name": "bord <3>", f"q_{qs[0]}": "1", f"q_{qs[1]}": "2"})
ok(req(client(), f"/p/{ptok}/quiz", {"name": "", f"q_{qs[0]}": "2", f"q_{qs[1]}": "1"})[0] == 400
   and req(client(), f"/p/{ptok}/quiz", {"name": "Y", f"q_{qs[0]}": "9"})[0] == 400, "quiz: namn och alla svar krävs")
h = html(req(v, "/quiz/stallning"))
ok(h.index("Anderssons") < h.index("Bord &lt;3&gt;") and h.count("Bord &lt;3&gt;") == 1 and "På en fest" not in h,
   "quiz: ställningen – bäst först, bästa resultat per lag, inget facit medan det är öppet")
ok("På en fest" not in html(req(v, "/quiz/stallning?facit=1")), "quiz: facit visas inte medan quizet är öppet")
req(t, "/quiz", {"csrf": c3, "action": "close"})
ok("På en fest" in html(req(v, "/quiz/stallning?facit=1")), "quiz: facit på skärmen när quizet är stängt")
ok(req(client(), "/quiz/stallning", follow=False)[0] == 303 and req(client(), "/p/" + "C" * 30 + "/quiz")[0] == 404, "quiz: ställningen kräver inloggning, fel bordslänk → 404")
pid = q("SELECT id FROM photos WHERE hidden=0 ORDER BY id LIMIT 1")
req(a, f"/photos/{pid[0][0]}", {"csrf": c, "action": "favorite"})
ok(q("SELECT favorite FROM photos WHERE id=?", pid[0][0])[0][0] == 1 and "★ Utvald" in html(req(a, "/photos")), "minnesbok: bild väljs ut")
ok(req(v, f"/photos/{pid[0][0]}", {"csrf": c2, "action": "favorite"})[0] == 403, "minnesbok: läsare kan inte välja bilder")
h = html(req(v, "/minnesbok"))
fav = q("SELECT file FROM photos WHERE id=?", pid[0][0])[0][0]
ok("Minnesbok" in h and h.count("/photos/img/") == 1 and fav in h and "Gästboken" in h and "Anderssons" in h, "minnesbok: utvalda bilder, gästbok och quiz")
ok(req(client(), "/minnesbok", follow=False)[0] == 303, "minnesbok: kräver inloggning")
req(t, "/quiz", {"csrf": c3, "action": "reset"})
ok(q("SELECT COUNT(*) FROM quiz_entries")[0][0] == 0, "quiz: nollställ")

# ---------------------------------------------------------------- planritning
h = html(req(a, "/seating/plan")); ok("data-floor" in h and h.count("data-ft=") == q("SELECT COUNT(*) FROM tables")[0][0], "planritning: alla bord ritas ut")
JP = {"Content-Type": "application/json", "X-CSRF-Token": c}
PLAN = {"ratio": "kvadrat", "tables": [{"id": t1, "x": 12.34, "y": 80, "rot": 90}], "labels": [{"text": "Dans<golv>", "x": 50, "y": 10}]}
ok(req(a, "/seating/plan", raw=json.dumps(PLAN).encode(), headers=JP)[0] == 200
   and tuple(q("SELECT pos_x, pos_y, rot FROM tables WHERE id=?", t1)[0]) == (12.3, 80.0, 90), "planritning: bordets läge sparas")
h = html(req(v, "/seating/plan"))
ok('data-x="12.3"' in h and "Dans&lt;golv&gt;" in h and "r-kvadrat" in h and "data-floor-label" not in h, "planritning: läsare ser planen (escapat) utan redigering")
bad = [{**PLAN, "tables": [{"id": t1, "x": 500, "y": 1}]}, {**PLAN, "ratio": "rund"}, {**PLAN, "labels": [{"text": "x", "x": 1, "y": 1}] * 31},
       {**PLAN, "tables": [{"id": t1, "x": "NaN", "y": 1}]}, {**PLAN, "labels": [{"text": " ", "x": 1, "y": 1}]}]
ok(all(req(a, "/seating/plan", raw=json.dumps(b).encode(), headers=JP)[0] == 400 for b in bad), "planritning: orimliga värden nekas")
ok(req(v, "/seating/plan", raw=json.dumps(PLAN).encode(), headers={**JP, "X-CSRF-Token": c2})[0] == 403
   and req(a, "/seating/plan", raw=json.dumps(PLAN).encode(), headers={**JP, "X-CSRF-Token": "x"})[0] == 403
   and req(a, "/seating/plan", {"csrf": c})[0] == 415, "planritning: roll, CSRF-header och JSON")

# ---------------------------------------------------------------- passkeys
import hashlib as _hl2, struct
from cryptography.hazmat.primitives import hashes as _hs
from cryptography.hazmat.primitives.asymmetric import ec as _ec2
def _cb(v):  # minimal CBOR-kodare för testets "authenticator"
    def head(major, n):
        return bytes([major << 5 | n]) if n < 24 else bytes([major << 5 | 24, n]) if n < 256 else bytes([major << 5 | 25]) + n.to_bytes(2, "big")
    if isinstance(v, int): return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes): return head(2, len(v)) + v
    if isinstance(v, str): return head(3, len(v.encode())) + v.encode()
    return head(5, len(v)) + b"".join(_cb(k) + _cb(x) for k, x in v.items())
b64e = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
ORIGIN = B; RPID = "127.0.0.1"
class Authenticator:
    def __init__(self): self.key = _ec2.generate_private_key(_ec2.SECP256R1()); self.cid = os.urandom(20); self.count = 0
    def authdata(self, flags, attested=False, rp=RPID):
        out = _hl2.sha256(rp.encode()).digest() + bytes([flags]) + self.count.to_bytes(4, "big")
        if attested:
            n = self.key.public_key().public_numbers()
            out += b"\0" * 16 + len(self.cid).to_bytes(2, "big") + self.cid + _cb({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})
        return out
    def create(self, challenge, flags=0x45, origin=ORIGIN):
        cd = json.dumps({"type": "webauthn.create", "challenge": challenge, "origin": origin}).encode()
        return {"clientDataJSON": b64e(cd), "attestationObject": b64e(_cb({"fmt": "none", "attStmt": {}, "authData": self.authdata(flags, True)}))}
    def get(self, challenge, flags=0x05, origin=ORIGIN, rp=RPID, key=None):
        cd = json.dumps({"type": "webauthn.get", "challenge": challenge, "origin": origin}).encode()
        ad = self.authdata(flags, rp=rp)
        sig = (key or self.key).sign(ad + _hl2.sha256(cd).digest(), _ec2.ECDSA(_hs.SHA256()))
        return {"id": b64e(self.cid), "clientDataJSON": b64e(cd), "authenticatorData": b64e(ad), "signature": b64e(sig)}
def pj(op, path, body, token=None):
    hd_ = {"Content-Type": "application/json"}
    if token: hd_["X-CSRF-Token"] = token
    r_ = req(op, path, raw=json.dumps(body).encode(), headers=hd_, follow=False)
    try: return r_[0], json.loads(r_[2]), r_[1]
    except ValueError: return r_[0], {}, r_[1]
dev = Authenticator()
st, o, _ = pj(t, "/account/passkey/start", {}, c3)
ok(st == 200 and o["rp"]["id"] == RPID and o["authenticatorSelection"]["userVerification"] == "required" and o["attestation"] == "none",
   "passkey: registrering kräver användarverifiering")
ok(pj(t, "/account/passkey/finish", {**dev.create(o["challenge"], origin="https://evil.example"), "name": "x"}, c3)[0] == 400, "passkey: fel origin nekas")
ok(pj(t, "/account/passkey/finish", {**dev.create(o["challenge"]), "name": "x"}, c3)[0] == 400, "passkey: en utmaning kan bara användas en gång")
o = pj(t, "/account/passkey/start", {}, c3)[1]
ok(pj(t, "/account/passkey/finish", {**dev.create(o["challenge"], flags=0x41), "name": "x"}, c3)[0] == 400, "passkey: utan användarverifiering nekas")
o = pj(t, "/account/passkey/start", {}, c3)[1]
ok(pj(a, "/account/passkey/finish", {**dev.create(o["challenge"]), "name": "x"}, c)[0] == 400, "passkey: utmaningen gäller bara användaren som bad om den")
o = pj(t, "/account/passkey/start", {}, c3)[1]
ok(pj(t, "/account/passkey/finish", {**dev.create(o["challenge"]), "name": "Toastmasterns <iPhone>"}, c3)[0] == 200
   and q("SELECT name FROM passkeys")[0][0] == "Toastmasterns <iPhone>", "passkey: läggs till")
ok("Toastmasterns &lt;iPhone&gt;" in html(req(t, "/account")), "passkey: syns på kontosidan (escapat)")
ok(pj(t, "/account/passkey/start", {}, "fel")[0] == 403 and pj(client(), "/account/passkey/start", {})[0] == 303, "passkey: registrering kräver CSRF och inloggning")
ok("data-passkey-login" in html(req(client(), "/login")), "passkey: knapp på inloggningssidan")
n = client(); st, o, _ = pj(n, "/login/passkey/start", {})
ok(st == 200 and o["userVerification"] == "required" and len(o["challenge"]) >= 32, "passkey: inloggning startas")
other = _ec2.generate_private_key(_ec2.SECP256R1())
ok(pj(n, "/login/passkey/finish", dev.get(o["challenge"], key=other))[0] == 401, "passkey: fel signatur nekas")
for label, kw in (("fel origin", {"origin": "https://evil.example"}), ("fel sajt (rpId)", {"rp": "evil.example"}), ("utan användarverifiering", {"flags": 0x01})):
    ch = pj(n, "/login/passkey/start", {})[1]["challenge"]
    ok(pj(n, "/login/passkey/finish", dev.get(ch, **kw))[0] == 401, f"passkey: {label} nekas")
ok(pj(n, "/login/passkey/finish", dev.get("påhittad-utmaning-" + "x" * 30))[0] == 401, "passkey: okänd utmaning nekas")
ok(req(n, "/login/passkey/finish", {"id": "x"}, follow=False)[0] == 415, "passkey: bara JSON (inget formulär från annan sajt)")
ch = pj(n, "/login/passkey/start", {})[1]["challenge"]; dev.count = 5
st, out, hdrs = pj(n, "/login/passkey/finish", {**dev.get(ch), "next": "/tm"})
ok(st == 200 and out == {"ok": True, "next": "/tm"} and "wp_session" in hdrs.get("Set-Cookie", "") and "HttpOnly" in hdrs.get("Set-Cookie", ""),
   "passkey: inloggning ger session och går tillbaka till appen")
ok(req(n, "/tm")[0] == 200 and "tmaster" in html(req(n, "/account")) and req(n, "/m/guests/new", {"csrf": "x"})[0] == 403, "passkey: inloggad som rätt användare med rätt roll")
ch = pj(client(), "/login/passkey/start", {})[1]["challenge"]; dev.count = 5
ok(pj(client(), "/login/passkey/finish", dev.get(ch))[0] == 401, "passkey: räknare som inte ökar nekas (kopierad nyckel)")
ch = pj(client(), "/login/passkey/start", {})[1]["challenge"]
ok(pj(client(), "/login/passkey/finish", {**dev.get(ch), "next": "https://evil.example/"})[1].get("next") in (None, "/"), "passkey: next till annan sajt ignoreras")
kid = q("SELECT id FROM passkeys")[0][0]
ok(req(a, f"/account/passkey/{kid}/ta-bort", {"csrf": c})[0] == 404 and req(t, f"/account/passkey/{kid}/ta-bort", {"csrf": "x"})[0] == 403,
   "passkey: bara ägaren kan ta bort, med CSRF")
req(t, f"/account/passkey/{kid}/ta-bort", {"csrf": c3}); dev.count = 9
ch = pj(client(), "/login/passkey/start", {})[1]["challenge"]
ok(not q("SELECT 1 FROM passkeys") and pj(client(), "/login/passkey/finish", dev.get(ch))[0] == 401, "passkey: borttagen nyckel fungerar inte längre")

# ---------------------------------------------------------------- aktivitet
gL = add_guest("Logg <Lisa>", 2)
req(a, f"/r/{gL[1]}")
ok(not q("SELECT 1 FROM activity WHERE guest_id=?", gL[0]), "aktivitet: er egen förhandstitt loggas inte")
req(client(), f"/r/{gL[1]}"); req(client(), f"/r/{gL[1]}/info"); req(client(), f"/r/{gL[1]}/photos")
vis = q("SELECT detail FROM activity WHERE guest_id=? AND kind='visit'", gL[0])
ok(len(vis) == 1 and vis[0][0] == "OSA-sidan", "aktivitet: ett besök per halvtimme och gäst")
DB.execute("UPDATE activity SET at = datetime('now', '-45 minutes') WHERE guest_id=?", (gL[0],)); DB.commit()
req(client(), f"/r/{gL[1]}/info")
ok(len(q("SELECT 1 FROM activity WHERE guest_id=? AND kind='visit'", gL[0])) == 2, "aktivitet: nytt besök efter en halvtimme")
req(client(), f"/r/{gL[1]}", {"answer": "yes", "name_1": "Lisa", "coming_1": "on"}, follow=False)  # följda redirects tappar X-Forwarded-For
req(client(), f"/r/{gL[1]}", {"answer": "no"}, follow=False)
rs = [x[0] for x in q("SELECT detail FROM activity WHERE guest_id=? AND kind='rsvp' ORDER BY id", gL[0])]
ok(rs == ["Svarade: kommer (1 av 2)", "Ändrade svaret: kommer inte"], f"aktivitet: OSA-svar och ändringar loggas ({rs})")
req(client(), "/login", {"username": "tmaster", "password": "helt-fel-losenord"})
req(client(), "/login", {"username": "tmaster", "password": "Talare-Skål-Tårta-77"})
lg = [tuple(x) for x in q("SELECT kind, username FROM activity WHERE kind LIKE 'login%' ORDER BY id DESC LIMIT 2")]
ok(lg == [("login", "tmaster"), ("login_failed", "tmaster")], "aktivitet: inloggningar och misslyckade försök loggas")
ok(not q("SELECT 1 FROM activity WHERE guest_id IS NOT NULL AND detail LIKE '%10.9.9.9%'") and not q("SELECT 1 FROM activity WHERE kind IN ('visit','rsvp') AND detail LIKE '%127.0.0.1%'"),
   "aktivitet: gästernas IP-adresser sparas inte")
h = html(req(a, "/aktivitet"))
ok("Logg &lt;Lisa&gt;" in h and "<Lisa>" not in h and "Ändrade svaret: kommer inte" in h and "Misslyckad inloggning" in h, "aktivitet: tidslinjen visas (escapat)")
h = html(req(a, f"/aktivitet?gast={gL[0]}&f=rsvp"))
ok("Svarade: kommer (1 av 2)" in h and "OSA-sidan" not in h and "tmaster" not in h, "aktivitet: filter per gäst och typ")
ok("Inloggning" in html(req(a, "/aktivitet?f=logins")) and "Logg &lt;Lisa&gt;" not in html(req(a, "/aktivitet?f=logins")), "aktivitet: filter för inloggningar")
ok(req(a, "/aktivitet?f=<script>&gast=abc&fore=x")[0] == 200, "aktivitet: konstiga parametrar ger ingen krasch")
ok(req(t, "/aktivitet")[0] == 403 and req(v, "/aktivitet")[0] == 403 and req(client(), "/aktivitet", follow=False)[0] == 303,
   "aktivitet: bara administratörer")
ok("/aktivitet" in html(req(a, "/")) and "/aktivitet" not in html(req(v, "/")) and "Visa aktivitet" in html(req(a, f"/m/guests/{gL[0]}")),
   "aktivitet: länk i menyn och på gästen, bara för admin")
req(a, f"/m/guests/{gL[0]}/delete", {"csrf": c})
ok(not q("SELECT 1 FROM activity WHERE guest_id=?", gL[0]), "aktivitet: raderas med gästen")
req = _req

# ---------------------------------------------------------------- säkerhetskopior
ok(req(v, "/backup")[0] == 403 and req(v, "/backup/now.db")[0] == 403, "läsare når inte säkerhetskopior")
h = html(req(a, "/backup")); m = re.search(r'href="/backup/files/(wedding-[0-9-]+\.db)"', h)
ok(m is not None, "daglig kopia skapas automatiskt vid start")
r = req(a, f"/backup/files/{m.group(1)}") if m else (0, {}, b"")
ok(r[0] == 200 and r[2][:16] == b"SQLite format 3\x00", "automatisk kopia går att ladda ner")
r = req(a, "/backup/now.db")
ok(r[0] == 200 and r[2][:16] == b"SQLite format 3\x00", "färsk kopia laddas ner")
import tempfile as _tf
_bk = _tf.NamedTemporaryFile(suffix=".db", delete=False); _bk.write(r[2]); _bk.close()
_bc = sqlite3.connect(_bk.name)
ok(_bc.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0 and _bc.execute("SELECT COUNT(*) FROM guests").fetchone()[0] > 0,
   "kopian innehåller data men inga inloggningssessioner")
_bc.close()
ok(req(a, "/backup/files/..%2Fwedding.db")[0] == 404 and req(a, "/backup/files/wedding.db")[0] == 404, "bara backupfiler kan hämtas")

# ---------------------------------------------------------------- 2FA med QR + headers
r = req(a, "/account/totp/start", {"csrf": c}); h = html(r)
ok("<svg" in h and "otpauth" not in h.split("<details")[0][:0] , "2FA-QR visas")
sec = re.search(r'<code class="secret">([A-Z2-7 ]+)</code>', h).group(1).replace(" ", "")
r = req(a, "/account/totp/confirm", {"csrf": c, "code": totp_now(sec)}); ok("aktiverad" in html(r), "2FA aktiveras via QR-nyckel")
ok(req(a, "/account/totp/start", {"csrf": c})[0] == 400 and req(a, "/account/totp/confirm", {"csrf": c, "code": "123456"})[0] == 400,
   "aktiv 2FA kan inte bytas utan att först stängas av")
r = req(client(), "/login", {"username": "testadmin", "password": NEW, "code": "１２３４５６"})
ok(r[0] == 401, "TOTP-kod med helbreddssiffror → 401, inte 500")
ok(req(a, "/m/guests/new", {"csrf": "å", "name": "x"})[0] == 403, "CSRF-token med icke-ASCII → 403, inte 500")
hd = req(client(), "/login")[1]
ok("'unsafe-inline'" not in hd["Content-Security-Policy"], "CSP utan unsafe-inline")
# ---------------------------------------------------------------- "Kommer" utan antal
req(a, "/m/guests/new", {"csrf": c, "name": "Familjen Ek", "invited_count": 4, "rsvp": "yes", "attending": "", "side": "Gemensam"})
ok(q("SELECT attending FROM guests WHERE name='Familjen Ek'")[0][0] == 4, "Kommer utan antal → alla 4 i hushållet")
ek = q("SELECT id FROM guests WHERE name='Familjen Ek'")[0][0]
req(a, f"/m/guests/{ek}", {"csrf": c, "name": "Familjen Ek", "invited_count": 4, "rsvp": "yes", "attending": "3", "side": "Gemensam"})
ok(q("SELECT attending FROM guests WHERE id=?", ek)[0][0] == 3, "angivet antal respekteras")
r = req(a, f"/m/guests/{ek}", {"csrf": c, "name": "Familjen Ek", "invited_count": 4, "rsvp": "yes", "attending": "5", "side": "Gemensam"})
ok(r[0] == 400 and q("SELECT attending FROM guests WHERE id=?", ek)[0][0] == 3, "fler som kommer än inbjudna nekas")
req(a, f"/m/guests/{ek}", {"csrf": c, "name": "Familjen Ek", "invited_count": 4, "rsvp": "no", "attending": "3", "side": "Gemensam"})
ok(q("SELECT attending FROM guests WHERE id=?", ek)[0][0] == 0, "Kommer inte → 0")

# ---------------------------------------------------------------- OSA via QR / kod
g = q("SELECT id, rsvp_token, rsvp_code FROM guests WHERE name='Bertil'")[0]
ok(g["rsvp_code"] and len(g["rsvp_code"]) == 10, "gäst har OSA-kod")
pub = client()
r = req(pub, f"/o/{g['rsvp_code']}", follow=False)
ok(r[0] == 303 and r[1]["location"] == f"/r/{g['rsvp_token']}", "QR-länk /o/KOD → gästportalen")
fmt = (g["rsvp_code"][:5] + "-" + g["rsvp_code"][5:]).lower()
r = req(pub, "/osa", {"code": f"  {fmt} "}, follow=False)
ok(r[0] == 303 and r[1]["location"] == f"/r/{g['rsvp_token']}", "manuell kod (gemener, bindestreck) fungerar")
ok("Er kod" in html(req(pub, "/osa")), "/osa visar kodformulär")
r = req(pub, "/osa", {"code": "AAAAA-AAAAA"}); ok(r[0] == 400 and "hittade ingen" in html(r), "fel kod → 400")
r = req(a, "/m/guests/qr"); h = html(r)
n_guests = q("SELECT COUNT(*) FROM guests")[0][0]
ok(r[0] == 200 and h.count('class="osa-card"') == n_guests and h.count("<svg") >= n_guests, f"utskriftsark med {n_guests} OSA-kort")
ok(fmt.upper() in h, "koden står på kortet")
r = req(a, "/m/guests/qr?scope=pending"); ok(html(r).count('class="osa-card"') == q("SELECT COUNT(*) FROM guests WHERE rsvp='pending'")[0][0], "filter: bara de som inte svarat")
req(a, "/m/guests/qr", {"csrf": c, "osa_card_footer": "Svara senast {osa_senast}"})
ok("Svara senast 1 april 2027" in html(req(a, "/m/guests/qr")), "standardtext under koden med datum")
r = req(a, "/m/guests/qr", {"csrf": c, "osa_card_footer": "Svara senast {osa_senast}\nVi ses, {namn}! ({antal} pers) <script>x</script>"})
h = html(r)
ok(r[0] == 200 and "Texten är sparad" in h and "Vi ses, Bertil! (1 pers)" in h and "Svara senast 1 april 2027" in h, "egen text med platshållare per hushåll")
ok("<script>x</script>" not in h and "&lt;script&gt;" in h, "text under koden escapas")
r = req(a, "/m/guests/qr", {"csrf": c, "osa_card_footer": "x" * 301}); ok(r[0] == 400 and "högst 300" in html(r), "för lång text nekas")
ok(req(a, "/m/guests/qr", {"csrf": "fel", "osa_card_footer": "hack"})[0] == 403, "texten kräver CSRF-token")
ok(req(v, "/m/guests/qr", {"csrf": c2, "osa_card_footer": "hack"})[0] == 403, "läsare kan inte ändra texten")
ok(req(v, "/m/guests/qr")[0] == 403, "läsare ser inte OSA-korten (koderna ger tillgång till gästernas svar)")
req(a, "/m/guests/qr", {"csrf": c, "osa_card_footer": ""})
ok(html(req(a, "/m/guests/qr")).count("osa-footer\" data-namn") == 0 or 'hidden>' in html(req(a, "/m/guests/qr")), "tom text → ingen rad på korten")
ok(q("SELECT value FROM settings WHERE key='osa_card_footer'")[0][0] == "", "tom text sparas")
req(a, "/m/guests/qr", {"csrf": c, "osa_card_footer": "Svara senast {osa_senast}"})
r = req(a, "/m/guests/qr.zip")
import zipfile as _zf
z = _zf.ZipFile(io.BytesIO(r[2])); names = z.namelist()
ok(r[0] == 200 and "gaster.csv" in names and sum(n.startswith("png/") for n in names) == n_guests and sum(n.startswith("svg/") for n in names) == n_guests, "zip med PNG, SVG och CSV")
ok(z.read([n for n in names if n.startswith("png/")][0])[:8] == b"\x89PNG\r\n\x1a\n", "PNG är giltig")
ok(fmt.upper() in z.read("gaster.csv").decode("utf-8-sig"), "CSV för koppling innehåller koden")
r = req(a, f"/m/guests/{g['id']}/qr.png"); ok(r[0] == 200 and r[1]["Content-Type"] == "image/png", "QR per gäst som PNG")
ok(req(a, f"/m/guests/{g['id']}/qr.exe")[0] == 404, "okänt format 404")
req(a, f"/m/guests/{g['id']}", {"csrf": c, "name": "Bertil", "invited_count": 1, "rsvp": "pending", "side": "Gemensam",
     "email": "b@example.se", "street": "=Storgatan 1", "postcode": "123 45", "city": "Ort"})
z = _zf.ZipFile(io.BytesIO(req(a, "/m/guests/qr.zip")[2]))
gcsv = z.read("gaster.csv").decode("utf-8-sig")
ok("Gatuadress;Postnummer;Ort" in gcsv and "'=Storgatan 1;123 45;Ort" in gcsv, "postadress i CSV för dokumentkoppling (formelskyddad)")
gL = add_guest("Łukasz & Zoë")
r = req(a, f"/m/guests/{gL[0]}/qr.svg")
ok(r[0] == 200 and "Lukasz_Zoe" in r[1]["Content-Disposition"], "QR-filnamn för namn utanför latin-1")
ok("OSA-kod" in req(a, "/m/guests/export.csv")[2].decode("utf-8-sig"), "CSV-export har OSA-kod")
ok(fmt.upper() in html(req(a, f"/m/guests/{g['id']}")), "gästsidan visar kod och QR")
ok(req(client(), "/m/guests/qr", follow=False)[0] == 303 and req(client(), "/m/guests/qr.zip", follow=False)[0] == 303, "OSA-kort kräver inloggning")
req(a, f"/m/guests/{g['id']}/newlink", {"csrf": c})
ok(req(client(), f"/o/{g['rsvp_code']}", follow=False)[0] == 404, "ny länk → gammal QR-kod slutar fungera")
# lås för länkar och koder (på från början; testernas inställningsformulär slår av det)
gl = add_guest("Låstest", 2)[0]
req(a, "/settings", {**SET, "lock_codes": "on"})
before = [tuple(x) for x in q("SELECT id, rsvp_token, rsvp_code FROM guests ORDER BY id")]; ptok_before = q("SELECT value FROM settings WHERE key='photo_token'")[0][0]
r = req(a, f"/m/guests/{gl}/newlink", {"csrf": c}); ok(r[0] == 423 and "låsta" in html(r), "lås: ny länk och kod för en gäst nekas")
ok(req(a, "/photos/bulk", {"csrf": c, "action": "new_token"})[0] == 423, "lås: ny länk till bordens QR-kod nekas")
ok([tuple(x) for x in q("SELECT id, rsvp_token, rsvp_code FROM guests ORDER BY id")] == before
   and q("SELECT value FROM settings WHERE key='photo_token'")[0][0] == ptok_before, "lås: inga länkar eller koder ändrades")
h = html(req(a, f"/m/guests/{gl}")); ok("/newlink" not in h and "🔒" in h and "rsvplink" in h, "lås: knappen är borta på gästen, länken visas fortfarande")
h = html(req(a, "/photos")); ok('value="new_token"' not in h and "🔒" in h, "lås: knappen är borta under Bilder")
ok(req(a, "/photos/bulk", {"csrf": c, "action": "approve_all"})[0] == 200, "lås: övriga åtgärder fungerar")
req(a, f"/m/guests/{gl}", {"csrf": c, "name": "Omdöpt hushåll", "invited_count": 2, "rsvp": "pending", "side": "Gemensam"})
ok(tuple(q("SELECT id, rsvp_token, rsvp_code FROM guests WHERE id=?", gl)[0]) in before and q("SELECT name FROM guests WHERE id=?", gl)[0][0] == "Omdöpt hushåll", "lås: att redigera en gäst ändrar aldrig länk eller kod")
req(a, "/settings", SET)
ok("/newlink" in html(req(a, f"/m/guests/{gl}")), "lås: avslaget visas knappen igen")
req(a, f"/m/guests/{gl}/delete", {"csrf": c})

for i in range(16): r = req(pub, "/osa", {"code": "BBBBB-BBBBC"})
ok(r[0] == 429 and "många" in html(r), "gissning av koder stoppas (rate limit)")

# ---------------------------------------------------------------- tackkort
h = html(req(a, "/tack")); ok(f'id="g{gA[0]}"' in h and "0 av" in h, "tackkort: de som kommer listas")
req(a, f"/tack/{gA[0]}", {"csrf": c, "gift_received": "<b>Vas</b>", "thanks_sent": "on"})
ok(tuple(q("SELECT gift_received, thanks_sent FROM guests WHERE id=?", gA[0])[0]) == ("<b>Vas</b>", 1), "tackkort: present och avbockning sparas")
h = html(req(a, "/tack")); ok("&lt;b&gt;Vas" in h and "<b>Vas" not in h and "1 av" in h, "tackkort: escapas och räknas")
ok(f'id="g{gA[0]}"' not in html(req(a, "/tack?f=kvar")), "tackkort: filtret visar bara de som är kvar")
ok(req(a, f"/tack/{gA[0]}", {"gift_received": "x"})[0] == 403 and req(v, f"/tack/{gA[0]}", {"csrf": c2, "gift_received": "x"})[0] == 403,
   "tackkort kräver CSRF och skrivbehörighet")
ok(q("SELECT gift_received FROM guests WHERE id=?", gA[0])[0][0] == "<b>Vas</b>", "tackkort oförändrat efter nekade försök")

# ---------------------------------------------------------------- leverantör → budget
VEND = {"csrf": c, "name": "Blomsterbutiken", "category": "Blommor & dekor", "status": "Förfrågan", "price": "8 000"}
req(a, "/m/vendors/new", VEND)
vid = q("SELECT id FROM vendors WHERE name='Blomsterbutiken'")[0][0]
ok(q("SELECT COUNT(*) FROM budget WHERE vendor_id=?", vid)[0][0] == 0, "leverantör som inte är bokad ger ingen budgetpost")
req(a, f"/m/vendors/{vid}", {**VEND, "status": "Bokad"})
b = q("SELECT item, category, estimated FROM budget WHERE vendor_id=?", vid)
ok(len(b) == 1 and tuple(b[0]) == ("Blomsterbutiken", "Blommor & dekor", 8000), "bokad leverantör → budgetpost med priset")
bid = q("SELECT id FROM budget WHERE vendor_id=?", vid)[0][0]
DB.execute("UPDATE budget SET actual = 7500, paid = 1 WHERE id = ?", (bid,)); DB.commit()
req(a, f"/m/vendors/{vid}", {**VEND, "status": "Bokad", "price": "9500"})
b = q("SELECT estimated, actual, paid FROM budget WHERE vendor_id=?", vid)
ok(len(b) == 1 and tuple(b[0]) == (9500, 7500, 1), "nytt pris uppdaterar budgeterat men rör inte faktiskt/betalt")
ok(f'href="/m/budget/{bid}"' in html(req(a, f"/m/vendors/{vid}")), "leverantören länkar till budgetposten")
req(a, f"/m/vendors/{vid}/delete", {"csrf": c})
ok(q("SELECT vendor_id FROM budget WHERE id=?", bid)[0][0] is None, "borttagen leverantör → budgetposten finns kvar utan koppling")

# ---------------------------------------------------------------- trycksaker
h = html(req(a, "/kort"))
ok(all(t in h for t in ("Save the date", "Inbjudan", "Tackkort", "Meny", "Program", "Välkomstskylt")) and "Anna &amp; Erik Exempel" in h,
   "trycksaker: förslagen finns och förhandsvisas med påhittad gäst")
cid = {r[0]: r[1] for r in q("SELECT kind, id FROM cards")}
inv = cid["invite"]
CARD = {"csrf": c, "title": "Inbjudan", "design": "modern", "color": "bla", "size": "a5", "audience": "all", "show_qr": "on",
        "eyebrow": "Välkommen", "heading": "<b>{namn}</b>", "body": "Vi gifter oss {datum}!", "footer": "OSA med koden {kod}"}
r = req(a, f"/kort/{inv}", CARD)
ok(r[0] == 200 and "Sparat" in html(r) and tuple(q("SELECT design, color, heading FROM cards WHERE id=?", inv)[0]) == ("modern", "bla", "<b>{namn}</b>"),
   "trycksaker: design, färg och text sparas")
ok(req(a, f"/kort/{inv}", {**CARD, "design": "<script>"})[0] == 400 and req(a, f"/kort/{inv}", {**CARD, "body": "x" * 1501})[0] == 400,
   "trycksaker: ogiltig design och för lång text nekas")
ok(req(a, f"/kort/{inv}", {**CARD, "csrf": "fel"})[0] == 403 and req(v, f"/kort/{inv}", {**CARD, "csrf": c2})[0] == 403,
   "trycksaker: kräver CSRF och skrivbehörighet")
h = html(req(a, f"/kort/{inv}/skriv-ut"))
n_households = q("SELECT COUNT(*) FROM guests")[0][0]
codes = [format_code(x[0]) for x in q("SELECT rsvp_code FROM guests")]
ok(h.count('class="pcard ') == n_households and all(k in h for k in codes) and h.count("<svg") >= n_households,
   "trycksaker: personlig inbjudan – ett kort per hushåll med egen kod och QR")
ok("&lt;b&gt;Bertil&lt;/b&gt;" in h and "<b>Bertil" not in h, "trycksaker: texter och namn escapas")
FREE = "Skanna <i>koden</i> och svara.\n\nVi längtar efter att se dig, {namn}!"
req(a, f"/kort/{inv}", {**CARD, "footer": FREE})
ok(q("SELECT footer FROM cards WHERE id=?", inv)[0][0] == FREE, "trycksaker: sista raden är fritext med radbrytningar")
h = html(req(a, f"/kort/{inv}/skriv-ut"))
ok("Skanna &lt;i&gt;koden&lt;/i&gt; och svara.\n\nVi längtar efter att se dig, Bertil!" in h and h.index('class="pc-qr"') < h.index("pc-footer"),
   "trycksaker: fritexten under QR-koden escapas och fyller i platshållare")
ok(req(a, f"/kort/{inv}", {**CARD, "footer": "x" * 801})[0] == 400, "trycksaker: för lång text under QR-koden nekas")
req(a, f"/kort/{inv}", CARD)
h = html(req(v, f"/kort/{inv}"))
ok(req(v, f"/kort/{inv}")[0] == 200 and not any(k in h for k in codes), "trycksaker: läsare ser förhandsvisning utan riktiga koder")
ok(req(v, f"/kort/{inv}/skriv-ut")[0] == 403, "trycksaker: läsare kan inte skriva ut kort med gästernas QR-koder")
ok(req(v, f"/kort/{cid['menu']}/skriv-ut")[0] == 200, "trycksaker: läsare kan skriva ut menyn")
h = html(req(a, f"/kort/{cid['thanks']}/skriv-ut"))
ok(h.count('class="pcard ') == q("SELECT COUNT(*) FROM guests WHERE rsvp='yes'")[0][0] and "och för &lt;b&gt;Vas" in h,
   "trycksaker: tackkort till dem som kom, med presenten i texten")
ok("Vigsel i parken" in html(req(a, f"/kort/{cid['program']}/skriv-ut")), "trycksaker: {program} fylls med körschemat")
ok(html(req(a, f"/kort/{cid['menu']}/skriv-ut?antal=3")).count('class="pcard ') == 3
   and html(req(a, f"/kort/{cid['menu']}/skriv-ut?antal=999")).count('class="pcard ') == 1, "trycksaker: antal kopior, med gräns")
r = req(a, "/kort/ny", {"csrf": c, "kind": "save"})
new_id = q("SELECT MAX(id) FROM cards")[0][0]
ok(r[0] == 200 and q("SELECT kind FROM cards WHERE id=?", new_id)[0][0] == "save", "trycksaker: ny trycksak från förslag")
ok(req(a, "/kort/ny", {"csrf": c, "kind": "hack"})[0] == 400, "trycksaker: okänt förslag nekas")
req(a, f"/kort/{new_id}/delete", {"csrf": c})
ok(not q("SELECT 1 FROM cards WHERE id=?", new_id), "trycksaker: ta bort")
ok(req(client(), "/kort", follow=False)[0] == 303, "trycksaker kräver inloggning")
h = html(req(a, f"/kort/{inv}"))
ok(h.count("data-pick-design=") == 11 and "Färgat papper: kraft" in h, "trycksaker: designväljare med 11 designer och pappersval")
req(a, f"/kort/{inv}", {**CARD, "design": "krans", "paper": "kraft"})
ok(tuple(q("SELECT design, paper FROM cards WHERE id=?", inv)[0]) == ("krans", "kraft"), "trycksaker: färgat papper sparas")
h = html(req(a, f"/kort/{inv}/skriv-ut"))
ok('p-kraft' in h and 'd-krans' in h and "A &amp; E" in h, "trycksaker: utskrift med färgat papper och initialer i kransen")
ok(req(a, f"/kort/{inv}", {**CARD, "paper": "neon"})[0] == 400, "trycksaker: okänt papper nekas")
r = req(a, "/kort/qr.svg?stil=hjartan&mitt=ringar")
ok(r[0] == 200 and r[1]["Content-Type"].startswith("image/svg+xml") and b"qr-fancy" in r[2] and b"EXEMPEL" not in r[2],
   "rolig QR: förhandsvisning i vald stil")
ok(req(a, "/kort/qr.svg?stil=<x>&mitt=ringar")[0] == 400 and req(client(), "/kort/qr.svg?stil=prickar&mitt=hjarta", follow=False)[0] == 303,
   "rolig QR: ogiltig stil nekas, kräver inloggning")
req(a, f"/kort/{inv}", {**CARD, "qr_style": "romb", "qr_center": "initialer", "qr_color": "svart"})
ok(tuple(q("SELECT qr_style, qr_center, qr_color FROM cards WHERE id=?", inv)[0]) == ("romb", "initialer", "svart"), "rolig QR: valen sparas")
h = html(req(a, f"/kort/{inv}/skriv-ut"))
ok(h.count("qr-fancy") == n_households and "q-svart" in h, "rolig QR: personliga kort får dekorativ kod i vald färg")
ok(req(a, f"/kort/{inv}", {**CARD, "qr_center": "drake"})[0] == 400, "rolig QR: okänt motiv nekas")
ok("qr-fancy" in html(req(a, "/m/guests/qr")) and "qr-fancy" in html(req(a, "/photos/cards")), "rolig QR på OSA-kort och bordskort för bilder")

# ---------------------------------------------------------------- låtönskemål
DB.execute("UPDATE guests SET rsvp='yes', attending=1, song='Dancing Queen' WHERE name='Bertil'")
DB.execute("UPDATE guests SET song='dancing queen!' WHERE id=?", (gA[0],))
DB.execute("UPDATE guests SET rsvp='yes', attending=2, song='<b>September</b>' WHERE name='Cecilia & Carl'")
DB.commit()
h = html(req(a, "/rapport/latar"))
ok(h.count("<li>") == 2 and "2 önskningar" in h and h.index("Dancing Queen") < h.index("September") and "&lt;b&gt;September" in h,
   "låtönskemål: ihopslagna, mest önskad först, escapade")
body = req(a, "/rapport/latar.csv")[2].decode("utf-8-sig")
ok("Dancing Queen;2;" in body and "Bertil" in body and "Familjen Andersson" in body, "låtönskemål som CSV till DJ:n")
ok(req(client(), "/rapport/latar", follow=False)[0] == 303, "låtönskemål kräver inloggning")

# ---------------------------------------------------------------- import av gästlistan
TSV = ("Namn\tE-post\tAntal\tGrupp\tSida\tGatuadress\tPostnummer\tOrt\tOkänd\n"
       "Familjen Östberg\tost@example.se\t4\tGrannar\tpartner a\tByvägen 3\t123 45\tÅre\tx\n"
       "Bertil\t\t1\t\t\t\t\t\t\n"
       "Fel Persson\tinte-en-adress\t2\t\t\t\t\t\t\n"
       "\t\t\t\t\t\t\t\t\n"
       "=Formel AB\t\t\t\t\t\t\t\t\n")
r = req(a, "/m/guests/import", {"csrf": c, "text": TSV}); h = html(r)
ok(r[0] == 200 and "<strong>2</strong> av 4" in h and "Finns redan" in h and "ogiltig e-postadress" in h and "okänd" in h,
   "import: förhandsvisning med dubblett, fel och okänd kolumn")
ok(not q("SELECT 1 FROM guests WHERE name='Familjen Östberg'"), "import: förhandsvisningen sparar inget")
ok(req(a, "/m/guests/import/spara", {"csrf": "fel", "text": TSV})[0] == 403
   and req(v, "/m/guests/import/spara", {"csrf": c2, "text": TSV})[0] == 403, "import kräver CSRF och skrivbehörighet")
r = req(a, "/m/guests/import/spara", {"csrf": c, "text": TSV})
g2 = q("SELECT invited_count, group_name, side, street, postcode, city, rsvp, rsvp_code IS NOT NULL FROM guests WHERE name='Familjen Östberg'")
ok("2 hushåll importerades" in html(r) and g2 and tuple(g2[0]) == (4, "Grannar", "Partner A", "Byvägen 3", "123 45", "Åre", "pending", 1),
   "import: hushåll sparas med adress, sida och egen OSA-kod")
ok(q("SELECT COUNT(*) FROM guests WHERE name='Bertil'")[0][0] == 1 and q("SELECT invited_count FROM guests WHERE name='=Formel AB'")[0][0] == 1,
   "import: dubbletter hoppas över, saknat antal blir 1")
req(a, "/m/guests/import/spara", {"csrf": c, "text": TSV})
ok(q("SELECT COUNT(*) FROM guests WHERE name='Familjen Östberg'")[0][0] == 1, "import: kan göras om utan dubbletter")
csv_bytes = "Namn;Antal\r\nGöran Åkesson;3\r\n".encode("cp1252")
body, hd = multipart({"csrf": c}, [("file", ("gaster.csv", csv_bytes, "text/csv"))])
ok("Göran Åkesson" in html(req(a, "/m/guests/import", raw=body, headers=hd)), "import: CSV-fil från Excel (cp1252, semikolon)")
ok("&lt;b&gt;" in html(req(a, "/m/guests/import", {"csrf": c, "text": "Namn\n<b>Hack</b>"})), "import: förhandsvisningen escapas")

# ---------------------------------------------------------------- cache-busting av statiska filer
import hashlib as _hl
from pathlib import Path as _P
_css = _P(__file__).resolve().parents[1] / "app" / "static" / "style.css"
_h = _hl.sha256(_css.read_bytes()).hexdigest()[:12]
page = html(req(client(), "/login"))
ok(f'/static/style.css?v={_h}' in page and "/static/app.js?v=" in page, "stilmall och skript länkas med innehållshash")
r = req(client(), f"/static/style.css?v={_h}"); ok(r[0] == 200 and "immutable" in r[1]["Cache-Control"], "versionerad fil cachas länge")
r = req(client(), "/static/style.css"); ok(r[0] == 200 and r[1]["Cache-Control"] == "no-cache", "oversionerad fil måste kontrolleras mot servern")
ok(req(client(), "/login")[1]["Cache-Control"] == "no-store", "sidor cachas aldrig")

r = req(client(), "/login", {"username": "nobody", "password": "x"*12}, headers={"X-Forwarded-Proto": "https"})
hx = req(client(), "/login", headers={"X-Forwarded-Proto": "https"})[1]
ok("strict-transport-security" in {k.lower() for k in hx.keys()}, "HTTPS via betrodd proxy → HSTS")
ok("strict-transport-security" not in {k.lower() for k in req(client(), "/login")[1].keys()}, "direkt http → ingen HSTS")
print(f"\n{sum(results)}/{len(results)} godkända")
sys.exit(0 if all(results) else 1)
