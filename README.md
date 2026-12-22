# Deskbird Automation

Automatisch je vaste Deskbird-bureau reserveren, elke week, via GitHub
Actions — zonder dat er een laptop of browser open hoeft te staan.

Dit project is gemaakt om te **forken**: iedereen draait zijn eigen, volledig
losstaande installatie met zijn eigen bureau(s), eigen inloggegevens en eigen
GitHub-configuratie. Niemand deelt data met iemand anders.

## 1. Wat is Deskbird Automation?

Een kleine Python-applicatie die namens jou een Deskbird-bureau reserveert op
de dag(en) die jij instelt, op het moment dat jij instelt — automatisch, via
een geplande GitHub Actions-workflow in jouw eigen fork van deze repository.

## 2. Wat lost het op?

Als je elke week hetzelfde vaste bureau wilt reserveren, moet je dat nu
handmatig doen, op tijd, elke week opnieuw. Dit project automatiseert dat
volledig: geen laptop nodig, geen browser, geen wekker — GitHub Actions doet
het werk, en je krijgt een e-mail bij succes of bij een probleem.

## 3. Hoe werkt het technisch op hoofdlijnen?

- **Authenticatie**: Deskbird gebruikt Firebase Authentication. De app wisselt
  een langlevende Firebase *refresh token* in voor een kortlevend ID-token via
  Google's publieke endpoint `securetoken.googleapis.com/v1/token`
  ([`auth.py`](src/deskbird_automation/auth.py)) — dit vereist geen browser en
  werkt onbemand.
- **Reserveren**: één bevestigd endpoint,
  `POST {DESKBIRD_API_BASE_URL}/v1.2/bookings`
  ([`deskbird_client.py`](src/deskbird_automation/deskbird_client.py)).
- **Planning**: datum/tijd-berekening gebeurt in de tijdzone uit jouw
  `config.yaml` (standaard `Europe/Amsterdam`), correct over de
  zomertijd/wintertijd-overgang heen, voordat dit wordt omgezet naar de
  Unix-milliseconden-timestamps die de API verwacht
  ([`scheduler.py`](src/deskbird_automation/scheduler.py)).
- **Duplicaatpreventie**: een klein JSON-bestand, `state/bookings.json`, houdt
  bij welke (bureau, datum)-combinaties al geboekt zijn. De workflow commit dit
  bestand terug naar jouw eigen fork na een succesvolle run.
- **Notificaties**: optionele e-mail voor elke belangrijke uitkomst (succes,
  bureau niet beschikbaar, authenticatie mislukt, API-storing, refresh-token
  gewijzigd) — zie [`notifications.py`](src/deskbird_automation/notifications.py).

### Bekende beperkingen (bewuste keuzes, geen bugs)

1. **Geen "check beschikbaarheid"-endpoint.** Er is geen bevestigd Deskbird-endpoint
   om bestaande boekingen op te vragen, dus de app leunt volledig op het
   antwoord van de boekings-aanroep zelf (`successfulBookings`).
2. **Geen automatische GitHub Secret-rotatie.** Als Firebase een nieuwe
   refresh token teruggeeft, wordt die nooit automatisch weggeschreven of
   gemaild — je krijgt een melding en werkt de secret zelf bij (zie
   [§15](#15-hoe-wijzig-je-werkdagen-bureaus-en-tijden)).
3. **Exacte starttijd niet gegarandeerd.** GitHub Actions `schedule`-triggers
   draaien in UTC en kunnen vertraagd zijn. Er lopen daarom twee triggers per
   dag (één voor wintertijd, één voor zomertijd); de app zelf controleert of
   de lokale tijd/weekdag daadwerkelijk klopt (zie §15 "guards" hieronder) en
   accepteert tot 45 minuten vertraging.
4. **State-bestand, geen Deskbird-boekingslijst**, zoals bij punt 1.
5. **Geen extra auth-headers/cookies** — alleen de ene geobserveerde
   `Authorization: Bearer <id_token>`-header.

## 4. Wat heb je nodig?

- Windows 11 met PowerShell (deze README gebruikt PowerShell-commando's).
- Een GitHub-account (persoonlijk, of binnen jullie organisatie — zie
  [§5](#5-hoe-fork-je-de-repository)).
- [Python 3.12 of hoger](https://www.python.org/downloads/) ("Add python.exe
  to PATH" aanvinken tijdens installatie).
- [Git voor Windows](https://git-scm.com/download/win).
- [GitHub CLI (`gh`)](https://cli.github.com/) — niet verplicht, maar maakt
  het instellen van secrets veel makkelijker.
- Een actief Deskbird-account bij jouw organisatie.

## 5. Hoe fork je de repository?

1. Open de centrale repository in je browser.
2. Klik rechtsboven op **Fork**.
3. Kies je eigen account (of een toegestane organisatie) als bestemming en
   bevestig. Je hebt nu je eigen kopie, bijvoorbeeld
   `github.com/<jouw-gebruikersnaam>/deskbird-automation`.

## 6. Hoe clone je jouw eigen fork?

```powershell
git clone https://github.com/<jouw-gebruikersnaam>/deskbird-automation.git
cd deskbird-automation
```

## 7. Hoe installeer je Python en de dependencies?

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

Controleer dat alles werkt:

```powershell
pytest -q
```

Alle tests gebruiken gemockte netwerkaanroepen — er wordt nooit echt
geboekt of gemaild tijdens het testen.

## 8. Hoe maak je jouw persoonlijke configuratie?

```powershell
copy config.example.yaml config.yaml
notepad config.yaml
```

`config.yaml` bevat **geen** inloggegevens — alleen welke bureaus, op welke
dagen en tijden, in welke tijdzone, en (optioneel) naar welk e-mailadres
notificaties moeten gaan. Voorbeeld:

```yaml
timezone: Europe/Amsterdam

notifications:
  email: jij@voorbeeld.nl

bookings:
  - weekday: tuesday
    zone_item_id: 1234567
    start_time: "07:00"
    end_time: "19:00"
    label: "Mijn bureau"

  - weekday: friday
    zone_item_id: 7654321
    start_time: "07:00"
    end_time: "19:00"
    label: "Mijn vrijdag-bureau"
```

- `weekday`: `monday`, `tuesday`, `wednesday`, `thursday`, `friday`,
  `saturday` of `sunday`.
- `zone_item_id`: het unieke ID van jouw bureau in Deskbird (zie
  [§9](#9-hoe-vind-je-jouw-eigen-deskbird-desk-ids)).
- `start_time` / `end_time`: optioneel, standaard `"07:00"`/`"19:00"`.
- `label`: optioneel, alleen gebruikt in logs/e-mails.
- Je mag zoveel `bookings`-items toevoegen als je wilt, ook meerdere op
  dezelfde weekdag.

**`config.yaml` wordt nooit gecommit** (staat in `.gitignore`) — de app leest
dit bestand lokaal, en de GitHub-workflow krijgt dezelfde inhoud via een
GitHub Secret (zie [§11](#11-hoe-stel-je-github-secrets-in)), niet via Git.

## 9. Hoe vind je jouw eigen Deskbird desk-ID's?

Er is geen bevestigd Deskbird-endpoint om bureaus met hun ID op te vragen, dus
dit moet je één keer handmatig uitzoeken:

1. Open `app.deskbird.com` in je browser en log in.
2. Open de Developer Tools (F12) → tab **Network** → vink **Preserve log**
   aan.
3. Reserveer het gewenste bureau handmatig, één keer, zoals je dat normaal
   zou doen.
4. Zoek in de Network-lijst naar de aanroep `POST .../v1.2/bookings` en open
   de **Request**-tab (niet de response). Het veld `zoneItemId` in de
   verstuurde JSON-body is het ID dat je in `config.yaml` nodig hebt.

## 10. Hoe stel je authenticatie in via HAR of browser-login?

Twee manieren, allebei via `setup_auth.py`:

**A. Interactieve browser-login (geen Playwright nodig? jawel, éénmalig):**

```powershell
pip install -r requirements-setup.txt
playwright install chromium
python -m deskbird_automation.setup_auth
```

Er opent een echt, wegwerpbaar browservenster naar Deskbird's inlogpagina.
Log in zoals je normaal zou doen (incl. eventuele MFA) — het script leest
nooit je wachtwoord of MFA-code; het observeert alleen het netwerkverkeer
voor de ene Firebase-aanroep die het al kent.

**B. Importeren uit een bestaande HAR-opname** (geen Playwright nodig):

```powershell
python -m deskbird_automation.setup_auth --har "C:\pad\naar\capture.har"
```

Werkt als je al een HAR-bestand hebt met een succesvolle
`securetoken.googleapis.com/v1/token`-aanroep erin (bijvoorbeeld uit een
sessie die al een tijdje open stond, zodat Firebase het token al eens heeft
ververst). Bevat de HAR alleen de eerste inlog (zonder ververs-aanroep), dan
vindt het script niets — laat de Deskbird-tab dan nog even open/actief en
exporteer opnieuw.

Beide paden valideren het token direct tegen de echte Firebase-refresh-call en
bieden daarna aan om `FIREBASE_API_KEY` en `DESKBIRD_FIREBASE_REFRESH_TOKEN`
voor je in GitHub Secrets te zetten (via `gh`, met jouw expliciete bevestiging
per secret) — zie ook [§11](#11-hoe-stel-je-github-secrets-in).

## 11. Hoe stel je GitHub Secrets in?

Ga naar jouw fork → **Settings** → **Secrets and variables** → **Actions** →
tab **Secrets** → **New repository secret**. Drie secrets zijn verplicht:

| Secret | Verplicht | Inhoud |
|---|---|---|
| `FIREBASE_API_KEY` | ja | gezet door `setup_auth.py` (zie §10), of handmatig |
| `DESKBIRD_FIREBASE_REFRESH_TOKEN` | ja | gezet door `setup_auth.py` (zie §10), of handmatig |
| `BOOKING_CONFIG_YAML` | ja | de **volledige inhoud** van jouw lokale `config.yaml` |

Voor `BOOKING_CONFIG_YAML`:

```powershell
Get-Content config.yaml -Raw | Set-Clipboard
```

Plak dit als de waarde van een nieuwe secret met exact die naam. Je
lokale `config.yaml` en deze secret moeten **inhoudelijk gelijk blijven** —
elke keer dat je `config.yaml` lokaal aanpast (zie
[§15](#15-hoe-wijzig-je-werkdagen-bureaus-en-tijden)), werk je deze secret op
dezelfde manier opnieuw bij.

E-mailnotificaties zijn optioneel en vereisen een aparte reeks secrets — zie
de volgende sectie, **E-mailnotificaties configureren**.

## E-mailnotificaties configureren

De automatisering kan na elke run een e-mail sturen: bij een succesvolle
boeking, een niet-beschikbaar bureau, een authenticatiefout, een API-storing,
of wanneer Firebase een nieuwe refresh token afgeeft (zie
[`notifications.py`](src/deskbird_automation/notifications.py)). Dit is
volledig optioneel: zonder SMTP-configuratie werkt de automatisering
onveranderd door, en verschijnt elke notificatie alleen in de GitHub
Actions-log in plaats van in je mailbox (zie "Zonder SMTP" hieronder).

### Gmail instellen

Gmail is het voorbeeld dat deze README gebruikt, met een eenvoudig SMTP App
Password — geen OAuth-flow nodig.

1. Gebruik een (bij voorkeur persoonlijk) Gmail-account.
2. Schakel tweestapsverificatie in op dat account, als dat nog niet aanstaat.
3. Maak een **App Password** aan via
   [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
4. Gebruik dit App Password als `SMTP_PASSWORD` — **nooit** je normale
   Gmail-wachtwoord.
5. Gebruik `smtp.gmail.com` als `SMTP_HOST` en `587` als `SMTP_PORT`.
6. Zet `SMTP_USE_TLS` op `true` (STARTTLS; verplicht voor Gmail op poort 587).

### GitHub Secrets instellen

Ga naar jouw fork → **Settings** → **Secrets and variables** → **Actions** →
tab **Secrets** (Repository secrets, geen Environment secrets) → **New
repository secret**. Maak elk van onderstaande secrets aan:

| Secret | Betekenis | Gmail-voorbeeld |
|---|---|---|
| `SMTP_HOST` | SMTP-server | `smtp.gmail.com` |
| `SMTP_PORT` | SMTP-poort | `587` |
| `SMTP_USERNAME` | SMTP-gebruikersnaam | je volledige Gmail-adres |
| `SMTP_PASSWORD` | SMTP-wachtwoord | je Google App Password |
| `SMTP_FROM` | afzenderadres | je Gmail-adres |
| `SMTP_USE_TLS` | STARTTLS inschakelen | `true` |

Het ontvangeradres zet je **niet** als secret, maar als
`notifications.email` in je lokale `config.yaml` (zie
[§8](#8-hoe-maak-je-jouw-persoonlijke-configuratie)) — die waarde komt
automatisch mee binnen de `BOOKING_CONFIG_YAML`-secret. Alleen als je geen
`notifications.email` in `config.yaml` zet, kun je optioneel alsnog een
`SMTP_TO`-secret toevoegen als ontvanger-fallback.

Deze secrets worden in `booking.yml` alleen doorgegeven aan de stap die de
boeking uitvoert (de enige stap die daadwerkelijk mail verstuurt) — niet aan
de rest van de workflow, en nooit gelogd.

### Andere mailproviders

Gmail is hier alleen als concreet voorbeeld uitgewerkt. Elke SMTP-provider
werkt, door simpelweg andere waarden voor dezelfde secrets in te vullen —
bijvoorbeeld voor Outlook / Microsoft 365: `SMTP_HOST=smtp.office365.com`,
`SMTP_PORT=587`, `SMTP_USE_TLS=true`, met je Microsoft-account en wachtwoord
(of een app-wachtwoord, als je organisatie MFA afdwingt) als
`SMTP_USERNAME`/`SMTP_PASSWORD`. De code zelf bevat geen Gmail-specifieke
logica.

### Zonder SMTP

- SMTP is volledig optioneel.
- De Deskbird-automatisering blijft zonder SMTP gewoon werken: boekingen zijn
  op geen enkele manier afhankelijk van succesvolle e-mailverzending.
- Zonder SMTP verschijnt elke notificatie alleen als logregel in de GitHub
  Actions-run, niet als e-mail.
- Een mislukte e-mail (verkeerde host, onbereikbare server, verkeerd
  wachtwoord) wordt gelogd met een duidelijke oorzaak, maar laat de boeking
  en de rest van de workflow ongemoeid — de run faalt er niet door.

### Testmail versturen zonder een echte boeking

Let op: een `dry_run`-run (zie
[§13](#13-hoe-voer-je-de-eerste-dry-run-uit)) verstuurt bewust **geen**
e-mail — die logt alleen wat er zou gebeuren, en raakt de mailserver dus niet.
Gebruik in plaats daarvan de losse `--test-email`-optie: die stuurt één
eenvoudige testmail via je SMTP-instellingen en doet verder **niets** anders
— geen Deskbird-aanroep, geen boeking, geen `config.yaml` nodig.

**Lokaal:**

```powershell
python -m deskbird_automation.main --test-email
```

Dit leest alleen je lokale `.env` (geen Firebase-login of `config.yaml`
nodig) en stuurt een mail met onderwerp `Deskbird Automation - Test e-mail`
naar het `SMTP_TO`-adres, met de tekst dat de SMTP-configuratie succesvol
getest is. In de terminal zie je `Test e-mail succesvol verzonden naar ...`
bij succes, of een duidelijke foutmelding (SMTP niet geconfigureerd,
verbindingsfout, of authenticatiefout) bij een probleem — nooit een crash.
Exitcode is `0` bij succes, `1` bij elk van die fouten.

**Vanuit GitHub Actions**, zonder de reguliere boekingsworkflow te starten:

**Actions** tab → workflow **Test e-mail** → **Run workflow**. Deze losse
workflow (`.github/workflows/test-email.yml`) heeft geen schedule, draait
dus nooit vanzelf, en roept uitsluitend `--test-email` aan met de
`SMTP_*`-secrets — niet `BOOKING_CONFIG_YAML` of de Firebase-secrets, want
die zijn er niet voor nodig.

## 12. Hoe activeer je GitHub Actions?

Een verse fork heeft Actions standaard **uitgeschakeld**. Ga naar het
tabblad **Actions** in jouw fork en klik op *"I understand my workflows, go
ahead and enable them"*.

## 13. Hoe voer je de eerste dry-run uit?

Elke nieuwe fork draait standaard in dry-run, ook al staat de schedule aan —
er wordt dus sowieso niet per ongeluk echt geboekt. Test het expliciet via:

**Actions** tab → workflow **Desk booking** → **Run workflow** → laat
`dry_run` op `true` staan → **Run workflow**.

Controleer de run-log: je ziet wat de app *zou* boeken, zonder dat het
gebeurt.

## 14. Hoe activeer je echte reserveringen?

1. **Settings** → **Secrets and variables** → **Actions** → tab
   **Variables** → **New repository variable**.
2. Naam: `DRY_RUN`, waarde: `false`.

Zonder deze stap blijft elke geplande run in dry-run, voor altijd — er is
geen andere manier om per ongeluk echt te boeken.

## 15. Hoe wijzig je werkdagen, bureaus en tijden?

1. Pas lokaal `config.yaml` aan.
2. Werk de `BOOKING_CONFIG_YAML`-secret bij met de nieuwe inhoud (zie
   [§11](#11-hoe-stel-je-github-secrets-in)) — anders gebruikt de workflow nog
   je oude instellingen.
3. Test met een handmatige dry-run (§13) voordat je erop vertrouwt.

**Over de twee dagelijkse triggers ("guards"):** de workflow draait élke dag
twee keer (00:01 wintertijd en 00:01 zomertijd, in UTC uitgedrukt). De app
zelf bepaalt welke van de twee de "echte" is voor het huidige seizoen: één
guard controleert of vandaag een geconfigureerde weekdag is, een tweede
controleert of de lokale tijd ook echt rond 00:01 ligt (met tot 45 minuten
marge voor een trage GitHub Actions-start). Een handmatige `workflow_dispatch`-run
negeert beide guards altijd.

## 16. Hoe pauzeer je automatisering?

- **Tijdelijk**: **Actions** tab → workflow **Desk booking** → **"..."** →
  **Disable workflow**.
- **Alleen echte boekingen stoppen, logica laten draaien**: zet de `DRY_RUN`
  repository-variable (§14) terug op `true` (of verwijder 'm).

## 17. Hoe haal je updates uit de oorspronkelijke repository binnen?

Eenmalig instellen:

```powershell
git remote add upstream https://github.com/<centrale-repo-eigenaar>/deskbird-automation.git
```

Daarna, telkens als je wilt bijwerken:

```powershell
git fetch upstream
git merge upstream/main
```

(Of gebruik de **"Sync fork"**-knop op de GitHub-pagina van jouw fork, voor
de eenvoudige gevallen zonder eigen wijzigingen in gedeelde bestanden.)

Dit raakt nooit je eigen `config.yaml` of `state/bookings.json` — die staan
niet in de centrale repository, dus er is niets om mee samen te voegen.

## 18. Troubleshooting

| Symptoom | Oorzaak | Actie |
|---|---|---|
| Workflow faalt direct op "config.yaml" / "BOOKING_CONFIG_YAML" | Secret niet gezet, of niet gelijk aan je lokale `config.yaml` | Zie [§11](#11-hoe-stel-je-github-secrets-in) |
| E-mail: "authenticatie mislukt" | Refresh token verlopen/ingetrokken | Run `python -m deskbird_automation.setup_auth` opnieuw |
| E-mail: "NIET beschikbaar" | Bureau al bezet voor die datum | Verwacht gedrag — de app probeert bewust geen ander bureau |
| E-mail: "API-storing" | Deskbird-API of netwerkprobleem na meerdere pogingen | Controleer Deskbird's status, run opnieuw via `workflow_dispatch` |
| E-mail: "refresh token is vernieuwd" | Firebase gaf een nieuwe refresh token terug (waarde nooit gemaild) | Run `setup_auth.py` opnieuw en werk de secrets bij |
| Workflow draait maar boekt niets | Beide guards (§15) hebben deze run geskipt — normaal voor de "verkeerde" van de twee dagelijkse triggers | Niets te doen; de andere trigger boekt |
| Workflow draaide niet in weken | GitHub schakelt geplande workflows na 60 dagen inactiviteit uit | Heractiveer onder **Actions**, en push een commit |

## 19. Veelgestelde vragen

**Kan ik meerdere bureaus op dezelfde dag boeken?**
Ja — voeg meerdere `bookings`-items met dezelfde `weekday` toe.

**Moet ik Playwright altijd geïnstalleerd hebben?**
Nee. Alleen voor de interactieve browser-login (§10A). HAR-import en de
geplande workflow zelf gebruiken Playwright nooit.

**Kan ik dit los van GitHub Actions lokaal draaien?**
Ja: `python -m deskbird_automation.main --rule all --ignore-schedule-guard`
na het instellen van `.env` (zie `.env.example`) en `config.yaml`.

**Wat als twee triggers per ongeluk tegelijk draaien?**
De workflow gebruikt een GitHub Actions `concurrency`-groep: een tweede run
wordt in de wachtrij gezet, nooit parallel uitgevoerd — er kan dus nooit een
race ontstaan bij het wegschrijven van `state/bookings.json`.

## 20. Beveiliging en privacy

- `config.yaml` bevat geen inloggegevens en wordt nooit gecommit; de
  bijbehorende GitHub Secret (`BOOKING_CONFIG_YAML`) wordt door de workflow
  alleen tijdelijk naar een lokaal bestand in de runner geschreven (nooit
  gelogd, nooit als command-line-argument, nooit als workflow-artifact) en
  na afloop altijd opgeruimd — ook als de run faalt.
- Firebase-tokens worden nooit gelogd, geprint, of in een foutmelding
  getoond — ook niet door `setup_auth.py`.
- Refresh-tokenrotatie wordt nooit automatisch weggeschreven of gemaild; je
  werkt dit altijd zelf bij, met expliciete bevestiging per secret.
- Elke fork is volledig geïsoleerd: eigen secrets, eigen configuratie, eigen
  reserveringshistorie. Er is geen gedeelde backend, geen gedeelde database.
- Zie ook [`setup_auth.py`](src/deskbird_automation/setup_auth.py)'s
  moduledocstring voor de volledige beveiligingseigenschappen van de
  onboarding-flow.

---

## Projectstructuur

```text
deskbird-automation/
├── src/deskbird_automation/
│   ├── auth.py              # Firebase refresh-token exchange
│   ├── deskbird_client.py   # POST /v1.2/bookings client
│   ├── booking_service.py   # Orchestratie: guards, auth, boeken, retries, state, notificaties
│   ├── scheduler.py         # Datum/tijd-berekening (generiek, config-gedreven)
│   ├── notifications.py     # SMTP e-mailnotificaties
│   ├── state.py             # Lokaal idempotency-statebestand
│   ├── config.py            # Config (env/secrets) + AppConfig (config.yaml)
│   ├── main.py               # CLI entrypoint (geplande runs)
│   └── setup_auth.py        # eenmalige, lokale onboarding (browser of HAR)
├── tests/                    # pytest-testsuite (mockt alle netwerkaanroepen)
├── .github/workflows/
│   ├── booking.yml          # één generieke, dagelijkse workflow
│   └── test-email.yml       # handmatige SMTP-testmail, geen schedule
├── config.example.yaml       # kopieer naar config.yaml (nooit gecommit)
├── state/bookings.json       # automatisch aangemaakt/bijgewerkt, door de workflow gecommit
├── Dockerfile                 # optioneel, alleen voor lokaal/handmatig gebruik
├── requirements.txt
├── requirements-dev.txt
├── requirements-setup.txt     # Playwright, alleen voor setup_auth.py — nooit in CI
└── .env.example
```

## Tests

```powershell
pip install -r requirements-dev.txt
pytest -q
```

Alle externe aanroepen (Firebase, Deskbird, SMTP) zijn gemockt; tests raken
nooit een echte API of versturen echte e-mail.

## First safe deployment checklist

1. [ ] `config.yaml` aangemaakt en ingevuld (§8-9).
2. [ ] `python -m deskbird_automation.setup_auth` (of `--har ...`) gedraaid,
       `FIREBASE_API_KEY`/`DESKBIRD_FIREBASE_REFRESH_TOKEN` secrets gezet (§10-11).
3. [ ] `BOOKING_CONFIG_YAML`-secret gezet, inhoud komt overeen met lokale
       `config.yaml` (§11).
4. [ ] GitHub Actions geactiveerd op je fork (§12).
5. [ ] Handmatige dry-run succesvol uitgevoerd (§13).
6. [ ] `DRY_RUN`-repository-variable op `false` gezet (§14) — pas als je
       zeker bent.
