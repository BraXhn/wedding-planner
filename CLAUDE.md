# Bröllopsplaneraren

Självhostad bröllopsplanerare för Louise & Anton (bröllop 22 maj 2027). Körs som Docker-container på Unraid och nås från internet på `https://gift.braxhn.net` via Cloudflare Tunnel. Gränssnitt, felmeddelanden, commit-meddelanden och dokumentation skrivs på **svenska**. Funktioner och drift för slutanvändaren: `README.md`.

## Kommandon

- `bash tests/run.sh` – hela testsviten (enhetstester + end-to-end mot riktig server med test-SMTP). Grön före varje commit.
- `DATA_DIR=./data uvicorn app.main:app --reload --port 8080` – lokal körning; engångslösenord för första admin skrivs i loggen.

## Arkitektur

Starlette (inte FastAPI) + Jinja2 + SQLite. Kryptot (scrypt, TOTP, tokens) bygger på standardbiblioteket i `app/security.py`, och QR-koder genereras av egen kod i `app/qr.py`. Det är medvetet: få beroenden i en internetexponerad app. Lägg till ett beroende bara när standardbiblioteket eller befintlig kod inte räcker, versionslåst i `requirements.txt`.

- `app/entities.py` – datamodellen. Tabeller, formulär, listvyer och CSV genereras från `ENTITIES`; inställningar från `SETTINGS_FIELDS`/`SETTINGS_DEFAULTS`.
- `app/db.py` – schema och migreringar. Nya fält i `ENTITIES` läggs till som kolumner automatiskt vid start; datamigreringar skrivs i `init_db()` och måste tåla att köras vid varje start.
- `app/core.py` – sessioner, behörighet, validering (`parse_form`), mallhjälpare (`render`, `asset`, `sv_date`).
- `app/people.py` – personer i ett hushåll (`guest_people`: namn, kommer, allergier); `coming_people()` ger en rad per person som kommer och används av matrapport, bordskort och placeringslista.
- `app/cards.py` + `app/routes_cards.py` – trycksaker (tabell `cards`, förslagen i `SEED` läggs in en gång). Kortet ritas av makrot `templates/_card.html`; designerna är bara CSS (`.d-*` design, `.c-*` färg, `.p-*` papper, `.s-*` format; mått i `cqw` så att förhandsvisning och utskrift blir lika). Designens bakgrund ligger i `.pcard-bg` och skrivs bara ut på vitt papper (`.p-vit`). `app.js` krymper innehållet via `--fit` när texten inte ryms. Mallvariabeln `items` är upptagen av menyn i `base.html`.
- `app/qr.py` – egen QR-generator. `qr_svg()` ger en vanlig kod (admin, nedladdning); `qr_svg_fancy()` ritar dekorativa moduler, hörn och ett motiv i mitten med `currentColor` och felkorrigering H när motiv finns. Ändras ritningen: provläs alla stilar × motiv med en avkodare (t.ex. zxing-cpp utanför repot) innan merge.
- `app/scheduler.py` – bakgrundstråd som en gång i timmen kör daglig säkerhetskopia (`backup.py`), veckobrevet (`digest.py`) och tidskapseln (`capsule.py`). Ett fel i ett jobb får aldrig stoppa de andra.
- `app/questions.py` – egna OSA-frågor (entitet `questions`, svar i `answers`); `app/seating_plan.py` – förslag på bordsplacering; `app/routes_import.py` – import av gästlistan.
- `app/routes_apps.py` – mobilapparna `/tm` (toastmaster) och `/plan` (planering) med egna manifest/ikoner och mallar `app_*.html` (`app_base.html` är ett eget skal utan huvudmenyn). Inloggningen skickar tillbaka till `next` bara om den matchar `APP_PATH`.
- `app/push.py` – Web Push (VAPID + aes128gcm med `cryptography`); `send()` skickar i bakgrundstråd, `programme_reminders()` körs varje minut från `scheduler.py`. Service workern `static/sw.js` serveras som `/tm/sw.js` och `/plan/sw.js` (scope per app) och ger offline-läge.
- `app/weather.py` – SMHI-prognos (snow1g), hämtas i bakgrunden och cachas; en sida väntar aldrig på SMHI. `app/receipts.py` – kvittofoton (samma omkodning som gästbilderna, i `DATA_DIR/receipts`).
- `app/routes_speaker.py` – talarens sida `/t/{token}` (token i `speeches.token`, skapas med `speech_token()`); `app/routes_rides.py` – samåkning.
- `app/passkeys.py` – WebAuthn (bara ES256, ingen attestering, UV krävs); utmaningarna hålls i minnet och förbrukas alltid vid första försöket. Rutterna ligger i `routes_account.py`.
- `app/routes_vendors.py` – delat körschema `/v/{token}` (`vendors.share_token`), PDF-dokument i `DATA_DIR/docs` och betalningsplanen (entitet `payments`). `app/routes_quiz.py` – quiz (`/p/{token}/quiz`, `/r/{token}/quiz`, entitet `quiz`) och minnesboken.
- Planritningen (`/seating/plan`) sparar bordens läge i procent (`tables.pos_x/pos_y/rot`) och etiketter i inställningen `floor_plan`; positionerna sätts av `app.js` (CSP tillåter inga inline-stilar).
- `app/activity.py` – aktivitetsloggen (`/aktivitet`, bara admin): `record()` och `record_visit()` (ett besök per halvtimme) anropas från gästportalen, OSA-svaret och inloggningen. Spara aldrig gästers IP-adresser där. Rensas efter 90 dagar av `scheduler.py`.
- `app/backup.py` – daglig SQLite-kopia i `DATA_DIR/backups` (bakgrundstråd som startas i `lifespan`).
- `app/routes_*.py` – en modul per område; registreras i `app/main.py` (ordningen spelar roll där specifika sökvägar krockar med `/m/{ent}/...`).
- `app/templates/`, `app/static/app.js`, `app/static/style.css` – all JS och CSS ligger i filerna (CSP tillåter inget inline).

## Säkerhetsinvarianter

Appen ligger ute på internet; varje ändring håller dessa:

- Inloggade vyer anropar `auth(request, write=…, admin=…, area=…)`; roller: admin, editor, toastmaster, viewer. Toastmaster är läsare (`user["readonly"]`) som får skriva i områdena `TOASTMASTER_AREAS` (tal, körschema, quiz) – skrivande vyer anger därför `area`. Läsare och toastmaster får aldrig se gästernas OSA-länkar, koder eller QR (de ger skrivrätt till gästens svar); kontrollera `user["readonly"]`, inte rollnamnet. Enda skrivundantaget för läsare: bocka av tal som hållna (`/dagen`, `/tm`). Talarens länk ger skrivrätt till talet och visas därför bara för den som får ändra tal.
- Varje POST verifierar CSRF: `csrf_form()` för formulär, `csrf_header()` för `fetch()`-anrop med JSON.
- Publika token-sidor (`/r/`, `/p/`, `/o/`, `/osa`, `/cal/`, `/api/`, `/t/`, `/v/`) anropar `public_rate_limit()` eller en egen `RateLimiter`, validerar token/nyckel mot ett strikt mönster (`TOKEN_RE`, `KEY_RE`, `normalize_code`) och svarar 404/401 utan att avslöja om den finns.
- SQL är parametriserad; tabell- och kolumnnamn kommer bara från `ENTITIES` (vitlista).
- Mallar autoescapar; `Markup` används bara för SVG som appen själv genererat.
- Statiska filer länkas via `{{ asset('fil') }}` (innehållshash i URL:en); annars visar Cloudflare gammal CSS efter en uppdatering.
- Uppladdade bilder kodas om med Pillow (tar bort EXIF/GPS); filnamn slumpas; allt skrivs under `DATA_DIR`. Dokument måste vara PDF (`%PDF-`), får slumpat filnamn och skickas alltid som bilaga (`Content-Disposition: attachment`), aldrig inbäddat.
- Leverantörens delade länk visar aldrig gästuppgifter och anteckningar bara för leverantörens egna programpunkter.
- Push-adresser från webbläsaren godkänns bara mot `push.ALLOWED_HOSTS` (https, port 443) – servern får aldrig anropa en adress som klienten valt fritt.
- Gästernas länkar och koder ändras aldrig av en uppdatering eller omstart (migreringen fyller bara i tomma). Allt som byter en befintlig länk eller kod anropar `require_codes_unlocked()` (inställningen `lock_codes`, på som standard) – inbjudningarna är skickade.
- Ny publik sökväg: lägg till den i bypass-tabellen för Cloudflare Access i `README.md`, annars når gästerna den inte.

## Tester

End-to-end i `tests/test_features.py` och `tests/test_basic.py` (HTTP mot servern, `ok(villkor, "beskrivning")`), enhetstester utan server i `tests/test_units.py`. Varje ny funktion får tester för både lyckat flöde och säkerhetsgränsen (CSRF, roll, rate limit, escaping). Testerna delar en databas och körs i ordning; rate-limit-tester ligger sist i sitt avsnitt. Spärren för publika anrop (120 per IP och tio minuter) delas av hela sviten – nya avsnitt med många publika anrop skickar `X-Forwarded-For` med en egen adress.

## Arbetsflöde och driftsättning

1. Ny gren från `main`, ändring + tester + rad i `CHANGELOG.md`.
2. Pull request mot `main`. GitHub Actions (`.github/workflows/build.yml`) kör testerna och bygger imagen.
3. Merge till `main` publicerar `ghcr.io/braxhn/wedding-planner:latest` (amd64+arm64); Unraid visar *update ready*. Tagg `vX.Y.Z` ger versionslåsta images.

Commits görs som `BraXhn <BraXhn@users.noreply.github.com>` så att ingen privat e-post hamnar i det publika repot. Dependabot öppnar PR:er för beroenden varje vecka.

## Drift (Unraid)

Containern kör som 99:100 utan capabilities (`entrypoint.sh` släpper root efter `chown` av `/data`). Rekommenderad koppling: containern och cloudflared på samma Docker-nätverk (`proxynet`), tunneln pekar på `http://wedding-planner:8080`. Serverns LAN-IP (`192.168.1.9:8080`) gav "connection refused" inifrån cloudflared-containern. All data finns i `/mnt/user/appdata/wedding-planner` (`wedding.db` + `photos/`).
