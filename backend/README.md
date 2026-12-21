# DCU Member Liga - Backend

This backend is built using **Python Flask** and is designed to run as a Google Cloud Function (`functions-framework`). It handles race management, results processing, league standings calculations, and user profiles.

## Project Structure

The project uses a modular architecture using Flask Blueprints and dedicated service classes.

### 1. Entry Point
*   **`main.py`**: The entry point for the Cloud Function.
    *   Initializes the Flask app.
    *   Registers all Blueprints from the `routes/` directory.
    *   Handles the Cloud Function request dispatch (`dcu_api`).

### 2. Routes (API Endpoints)
The API logic is split into domain-specific Blueprints in the `routes/` directory:

*   **`routes/races.py`**: CRUD operations for Races and the "Refresh Results" trigger.
*   **`routes/users.py`**: User profile management, signup, participants list, and detailed stats.
*   **`routes/league.py`**: League settings (points schemes) and global standings calculation.
*   **`routes/admin.py`**: Admin verification dashboard, trainer management/approval.
*   **`routes/integration.py`**: External OAuth flows (Strava + Zwift), webhook intake, and proxy endpoints (Zwift routes/segments, Clubs).
*   **`routes/seed.py`**: Tools for generating test data (participants, race results) for development.

### 3. Shared Extensions
*   **`extensions.py`**: Handles infrastructure initialization.
    *   Initializes Firebase Firestore (`db`).
    *   Manages Service Singletons (Zwift, Strava) to ensure efficient connection reuse.

### 4. Services & Business Logic
The core logic resides in the `services/` directory.

#### Results Processing Engine (`services/results/`)
The complex logic for calculating race results is organized into specialized components:

1.  **`ResultsProcessor.py`** (Orchestrator): 
    *   The main controller that coordinates the flow.
    *   Fetches race config -> Fetches data (via Fetcher) -> Calculates points (via Scorer) -> Saves to DB.
    *   Ensures that "Live Processing" and "Manual Recalculation" use identical logic.

2.  **`services/results/zwift_fetcher.py`**: 
    *   Handles all interactions with the Zwift API.
    *   Fetches event subgroups, finishers, and segment efforts.
    *   Normalizes raw API data into standard internal formats.

3.  **`services/results/race_scorer.py`**: 
    *   **Pure Business Logic**. Calculates points for a single race.
    *   Handles Finish Points, Sprint Points, Split Times.
    *   Applies Disqualifications (DQ) and Declassifications.
    *   Sorts riders based on Total Points and Finish Time.

4.  **`services/results/league_engine.py`**:
    *   **Single Source of Truth** for all league points calculations.
    *   Calculates per-race league points based on race type (see below).
    *   Aggregates results across all races for global standings.
    *   Applies "Best X Races" rules.
    *   Handles exclusion logic (e.g., must finish or score points to be listed).

#### League Points Calculation by Race Type

The `LeagueEngine` determines league points differently depending on the race type:

| Race Type | Ranking Criteria | Notes |
|-----------|------------------|-------|
| **time-trial** | `finishTime` (asc), or segment progress + `worldTime` for non-finishers | Fastest finisher wins. Non-finishers ranked by furthest segment reached, then by crossing time. |
| **scratch** | `finishTime` (asc) | Fastest finisher wins. DNF riders excluded from ranking. |
| **points** | `totalPoints` (desc), `finishRank` (asc) as tie-breaker | Highest points wins. Finish position breaks ties. |

For all race types:
*   DQ'd riders receive 0 league points.
*   Declassified riders are ranked after non-declassified riders.
*   After changing DQ, DC or EX marks, use **Recalculate Points** on the admin Results tab (`POST /races/<id>/results/recalculate`). It rescores the stored results and updates the standings without fetching from Zwift.
*   Excluded riders are omitted entirely.
*   League points are assigned from the configured `leagueRankPoints` array (e.g., `[50, 48, 46, ...]`).

#### Integration Services
*   `services/zwift.py`: Official Zwift Developer API client (OAuth, Profile, Events, Subscriptions, Activity feed).
*   `services/zwiftracing.py`: Fetches ZP/ZR rating and phenotype data.
*   `services/strava.py`: Strava API integration (Activities, Streams, OAuth).
*   `services/zwift_game.py`: Static game data (Routes, Segments) from `data/`.
    *   Refresh route/road/segment JSON from Sauce for Zwift with:
        `conda run -n py311 python backend/scripts/sync_sauce_data.py`
    *   See root `AGENTS.md` (“Zwift Route / Segment Data”) for details.

## Key Workflows

### Race Result Calculation
1.  **Trigger**: `POST /races/<id>/results/refresh`
2.  **Flow**:
    *   `routes/races.py` calls `ResultsProcessor.process_race_results()`.
    *   `ResultsProcessor` uses `ZwiftFetcher` to get live data.
    *   `ResultsProcessor` passes raw data to `RaceScorer` to assign points.
    *   Results are saved to Firestore (`races/{id}`).
    *   `ResultsProcessor` triggers `LeagueEngine` to update global standings.

### League Standings Update
1.  **Trigger**: Auto-triggered after race results, or manual `GET /league/standings`.
2.  **Flow**:
    *   Fetches all Race results and league settings from Firestore.
    *   `LeagueEngine` calculates league points for each race based on race type:
        *   **Time trials**: Ranked by finish time, or segment progress for non-finishers.
        *   **Scratch races**: Ranked by finish time (fastest wins).
        *   **Points races**: Ranked by total points (highest wins).
    *   Per-race league points are aggregated per rider.
    *   "Best X Races" logic applied if configured.
    *   Final standings table saved to Firestore (`league/standings`).

## Test Data & Seeding Module

The backend includes a dedicated module (`routes/seed.py`) for generating realistic test data. This is crucial for developing and testing the league logic without waiting for live Zwift events.

### Core Capabilities

1.  **Participant Seeding (`POST /admin/seed/participants`)**
    *   Generates `count` (default 20) fake users.
    *   Assigns realistic Danish names (e.g., "Magnus Nielsen", "Emma Hansen") and local cycling clubs.
    *   Creates corresponding Firestore documents with `isTestData: True` flag.

2.  **Race Result Simulation (`POST /admin/seed/results`)**
    *   Simulates race outcomes for specified race IDs.
    *   **Live Simulation Support**: Accepts a `progress` parameter (0-100%).
        *   If `progress < 100`: Generates intermediate results (sprints completed, but no finish times yet).
        *   If `progress = 100`: Generates full results with final finish times.
    *   **Randomized Performance**:
        *   Shuffles participants into different categories.
        *   Generates random finish times with realistic gaps.
        *   Generates random segment/sprint times.

3.  **Integration with Scoring Engine**
    *   Crucially, the seeder **does not calculate points itself**.
    *   It generates *raw* timing data (finish times, sprint elapsed times).
    *   It then calls the real `ResultsProcessor.recalculate_race_points()` method.
    *   This ensures that the **test data validates the actual business logic** used for live races.

## Development
*   **Requirements**: `requirements.txt`

## Run Backend Locally

The backend runs as a local Cloud Function through `functions-framework`.

### 1) Go to backend folder

```bash
cd backend
```

### 2) Create and activate a virtual environment (recommended)

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3) Install dependencies

```bash
pip install -r requirements.txt
```

### 4) Configure environment variables

Create/update `backend/.env` with required secrets and local flags.

For local frontend usage, make sure this is set:

```env
ALLOW_LOCALHOST=true
```

For admin email sending (Zoho SMTP), also configure:

```env
ZOHO_SMTP_HOST=smtp.zoho.eu
ZOHO_SMTP_PORT=587
ZOHO_SMTP_USE_TLS=true
ZOHO_SMTP_USER=your-full-zoho-email
ZOHO_SMTP_APP_PASSWORD=your-zoho-app-password
```

Notes:
- `ZOHO_SMTP_USER` must be the full mailbox address used for SMTP login.
- `ZOHO_SMTP_APP_PASSWORD` is generated in Zoho Security > App Passwords (2FA required).
- In production, provide these via GitHub repo secrets so deploy writes them to Cloud Functions env.

Campaign delivery (the admin **Campaign** choice) uses Zoho Campaigns, not the mailbox. Individual and Group still use the SMTP settings above. The free Campaigns plan allows 2,000 stored contacts and 6,000 emails per calendar month.

```env
ZOHO_CAMPAIGNS_CLIENT_ID=self-client-id
ZOHO_CAMPAIGNS_CLIENT_SECRET=self-client-secret
ZOHO_CAMPAIGNS_REFRESH_TOKEN=refresh-token
ZOHO_CAMPAIGNS_FROM_EMAIL=info@dansk-ecykling.dk
ZOHO_CAMPAIGNS_TOPIC_ID=
ZOHO_CAMPAIGNS_LIST_KEY=
```

Notes:
- Create a Self Client at `https://api-console.zoho.eu` and exchange an authorization code at `https://accounts.zoho.eu/oauth/v2/token`. Scopes: `ZohoCampaigns.campaign.CREATE`, `ZohoCampaigns.campaign.UPDATE`, `ZohoCampaigns.contact.CREATE`, `ZohoCampaigns.contact.UPDATE`, `ZohoCampaigns.contact.READ`.
- `ZOHO_CAMPAIGNS_FROM_EMAIL` must be a verified Campaigns sender. The domain needs the Campaigns SPF include, DKIM, and a DMARC record.
- If the account has one topic, the send uses it automatically. Set `ZOHO_CAMPAIGNS_TOPIC_ID` when there is more than one.
- A campaign to more than 40 people is sent to the standing list in `ZOHO_CAMPAIGNS_LIST_KEY`. Contacts already on that list are kept. Missing contacts are added, and a missing or changed first name is written onto the contact. Smaller campaigns still create a temporary list, so a test send does not go to every rider.
- `BACKEND_URL` must be the public API URL. Campaigns fetches the message HTML from `{BACKEND_URL}/campaign-content/{token}` while the campaign is created.
- Add the same values as repository secrets (Settings → Secrets and variables → Actions). The deploy job does not select a GitHub Environment, so secrets stored only on an Environment are empty in the workflow. The deploy fails and prints the missing names instead of uploading blank values. Values are written to an env file, so a comma or `#` in a secret no longer drops the variables that follow it.

### 5) Start backend on port 8080

```bash
python -m functions_framework --target dcu_api --source main.py --debug --port 8080
```

You should see output similar to:

- `Running on http://127.0.0.1:8080`
- `Debugger is active`

### 6) Quick verification

Open one of these in a browser:

- `http://127.0.0.1:8080/races`
- `http://127.0.0.1:8080/routes`

If those return JSON, the backend is running correctly.

## Data Inspection Tools

A utility script is available for easily inspecting Firestore data and outputting it as JSON (friendly for AI agents).

*   **Location**: `backend/scripts/inspect_data.py`
*   **Usage**:
    *   List collections: `python backend/scripts/inspect_data.py --list-collections`
    *   Get collection data: `python backend/scripts/inspect_data.py --collection <NAME>`

### Schema health check (read-only)

Use the schema health script to validate canonical structure and detect deprecated fields.

*   **Location**: `backend/scripts/schema_health_check.py`
*   **Usage**:
    *   `conda run -n py311 python backend/scripts/schema_health_check.py`

### Release gates

Run these checks before shipping schema/data-structure changes:

*   `conda run -n py311 python backend/scripts/schema_health_check.py`
*   `conda run -n py311 python -m pytest backend/tests`
*   (optional wrapper) `conda run -n py311 python backend/scripts/run_release_gates.py`

### Archival migration scripts

Migration scripts under `backend/scripts/migrate_*.py` are retained for historical one-time use only and are not part of routine maintenance.

Additional one-off cleanup/fix scripts are also archival (for example:
`consolidate_consents.py`, `consolidate_verification.py`,
`cleanup_verification_schema.py`, `fix_verification_status.py`,
`fix_auth_mappings.py`, `init_settings.py`).

## Firestore index configuration

The repository tracks Firestore index configuration at:

*   `firestore.indexes.json`

When composite indexes are introduced for new queries, update this file and deploy with Firebase CLI in your normal infra workflow.

## Admin Management Tools

Scripts are provided to manage user roles (specifically the `admin` custom claim) without direct database editing.

*   **Location**: `backend/scripts/`
*   **Check Admin Status**:
    *   `python backend/scripts/get_user_claims.py --email <USER_EMAIL>`
*   **Grant Admin Access**:
    *   `python backend/scripts/set_admin_claim.py --email <USER_EMAIL> --admin true`
*   **Revoke Admin Access**:
    *   `python backend/scripts/set_admin_claim.py --email <USER_EMAIL> --admin false`

### Zwift event signup cleanup (admin)

Use `backend/scripts/zwift_event_participants.py` to manually register or
unregister riders on Zwift subgroup pens when fixing bad signups.

Requires `ZWIFT_CLIENT_ID` / `ZWIFT_CLIENT_SECRET` in `backend/.env`. For
`--zwift-id` lookups, Firestore credentials are also required (see AGENTS.md).

**Single rider**

```bash
# Unregister from pens (uses Zwift public UUID)
conda run -n py311 python backend/scripts/zwift_event_participants.py unregister \
  --public-id <zwift-public-uuid> \
  --subgroup-id 7158675 --subgroup-id 7158679

# Register on a pen (lookup public UUID from Firestore users/{zwiftId})
conda run -n py311 python backend/scripts/zwift_event_participants.py register \
  --zwift-id 1747183 \
  --subgroup-id 7158674
```

**Batch fixups**

Copy `backend/scripts/zwift_signup_batch.example.json` to
`backend/scripts/local/` (that folder is gitignored) and run:

```bash
conda run -n py311 python backend/scripts/zwift_event_participants.py apply \
  --batch backend/scripts/local/my_fixups.json
```

**The Classic subgroup reference (Race 4 grouped mode)**

| Group | Category | Pen | Subgroup ID |
|-------|----------|-----|-------------|
| High End | Diamond | A | 7158672 |
| High End | Ruby | B | 7158673 |
| Mid | Emerald | A | 7158675 |
| Mid | Sapphire | B | 7158674 |
| Mid | Amethyst | C | 7158676 |
| Low End | Platinum | A | 7158679 |
| Low End | Gold | B | 7158677 |
| Low End | Silver | C | 7158678 |
| Low End | Copper | D | 7158680 |

API reference: `zwift_api_docs.md` sections on
`batch-register` / `batch-unregister`.

## Admin Email Endpoint

The admin users workflow supports sending plain-text emails to selected users:

- Endpoint: `POST /admin/users/send-email`
- Auth: Admin Firebase token (`Authorization: Bearer <id-token>`)
- Request body:

```json
{
  "userIds": ["<firestore-user-doc-id>"],
  "subject": "Race update",
  "message": "Hello riders, ... "
}
```

- Response includes a `summary` object with `requested`, `sent`, `failed`, and `skipped` counts.
- Invalid/missing recipient emails are skipped safely.

## Zwift Integration

### OAuth & Profile

When a user connects their Zwift account via OAuth (`/zwift/callback`, completed by the logged-in rider in `POST /zwift/confirm`), the backend:

1. Exchanges the auth code for tokens (stored in `zwift_tokens/{userDocId}`)
2. Fetches `GET /api/link/racing-profile?includeCompetitionMetrics=true`
3. Stores all `competitionMetrics` fields in `zwiftProfile` on the user document:

| Field | Description |
|---|---|
| `ftp` | Functional Threshold Power (watts) |
| `zftp` | Zwift's calculated FTP — used for CE categorisation |
| `zmap` | Zwift's Maximal Aerobic Power (1-min) — used for CE categorisation |
| `racingScore` | Official Zwift Racing Score |
| `powerCompoundScore` | Proprietary combined power metric |
| `vo2max` | Estimated VO2max |
| `category` | Zwift CE category (mixed-gender) |
| `categoryWomen` | Zwift CE category (women's events) |
| `weightInGrams` | Rider weight at time of snapshot |

4. Automatically subscribes the user to `activity` and `racing-score` webhooks

### Webhooks (`POST /zwift/webhook`)

All valid incoming payloads are logged to the `zwift_webhooks` Firestore collection regardless of type. The endpoint is open, so it is only a hint: data is always fetched from Zwift with the rider's own token, the `activityId` must be numeric, and an activity already stored for one rider keeps its `userId` (a second rider who can read it is added to `otherUserIds`). Limits per minute: 120 events per address and 20 per rider.

| `notificationType` | Action |
|---|---|
| `ActivitySaved` | Fetches and stores full activity via `/api/thirdparty/activity/{activityId}` |
| `RacingScoreUpdated` / `PowerCurveMetricsUpdated` | Re-fetches `competitionMetrics` → `zwiftProfile` **and** `power-profile` → `zwiftPowerCurve` |
| `UserDisconnected` | Deletes the user's `zwift_tokens` doc and clears `connections.zwift` |
| `WorkoutProgressChanged` | Logged only, not handled |

### Nightly Stats Refresh

A GitHub Actions cron job runs nightly at **03:00 UTC** (`POST /admin/refresh-zr-stats`):
- Batch-fetches **ZwiftRacing** (vELO) stats for all registered riders
- Updates `zwiftRacing.currentRating`, `max30Rating`, `max90Rating`, `phenotype`
- Stores `max30Rating` as `max(ZR max30, current)` so a ZR max30 of 0 cannot undercut a real current vELO
- Re-evaluates liga category status based on new `max30Rating`

Note: `competitionMetrics` (FTP, zFTP, etc.) is kept current via the `RacingScoreUpdated` webhook, not the nightly job.

### Backfill for Existing Users (`POST /admin/refresh-zwift-profile`)

Run this once after deploy to backfill users who connected Zwift before the full metrics + subscriptions were in place. For each user with a valid token it:
- Re-fetches and stores all `competitionMetrics` fields into `zwiftProfile`
- Re-fetches and stores the full `power-profile` into `zwiftPowerCurve`
- Subscribes them to `activity`, `racing-score`, and `power-curve` webhooks

Accepts an admin Firebase token or the scheduler secret. Idempotent — safe to run multiple times. Users whose refresh token has expired will be reported as `skipped` and would need to re-link Zwift.

```bash
curl -X POST https://<backend-url>/admin/refresh-zwift-profile \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  --data "{}"
```

Note (Cloud Functions / Google Front End): send an explicit body on POST (for
example `--data "{}"`). Without it, some clients may receive `411 Length Required`.

#### Chunked mode (recommended)

The endpoint supports chunked execution to avoid gateway timeouts on large backfills:

- `chunkSize` (default `25`, max `200`)
- `cursor` (document ID returned as `nextCursor`)
- `maxSeconds` (time budget per request, default `45`)
- `subscribe` (default `false`; set `true` only if you also want to force re-subscribe webhooks during backfill)

The endpoint returns:

- `processed`, `updated`, `skipped`, `errors`
- `timedOut`
- `nextCursor`
- `done`

Proven stable settings for production backfill:

- `chunkSize=25`
- `maxSeconds=40`
- `subscribe=false`

Example:

```bash
curl -X POST https://<backend-url>/admin/refresh-zwift-profile \
  -H "X-Scheduler-Token: <scheduler-secret>" \
  -H "Content-Type: application/json" \
  --data '{"chunkSize":25,"maxSeconds":40,"subscribe":false}'
```

### Weight History Retention

To preserve verification evidence without growing user docs indefinitely, historical
weight snapshots are stored in a subcollection:

- `users/{userId}/weight_history/{entryId}`
- Current snapshot remains at `users/{userId}.zwiftProfile`

Each history entry includes:

- `capturedAt`
- `expiresAt` (for Firestore TTL)
- `weightInGrams`, `weightKg`
- `source`, `trigger`
- optional `raceId`, `activityId`, `profileUpdatedAt`

Enable Firestore TTL on `expiresAt` for the `weight_history` collection group.
Default retention is 30 days (`WEIGHT_HISTORY_RETENTION_DAYS`, minimum enforced 30).

### Weight History Backfill (`POST /admin/weight-history/backfill`)

Use this endpoint to seed history from currently stored `zwiftProfile` values.
Supports chunked execution to avoid timeouts:

- `chunkSize` (default `50`, max `200`)
- `cursor` (last processed user document ID)
- `maxSeconds` (default `45`, max `240`)
- `dedupeMinutes` (default `1440`)
- `retentionDays` (default `30`, minimum `30`)

Response fields:

- `processed`, `written`, `skipped`, `errors`
- `timedOut`
- `nextCursor`
- `done`

