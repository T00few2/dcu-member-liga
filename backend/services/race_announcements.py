"""Race-day post for the Discord announcement channel, approved by an admin first.

On a race day the bot's regular poll (`GET /bot/pending`) makes `sync` write one Danish draft
for the day (doc id = the Copenhagen date, covering every race that day). The bot shows it in
the admin channel with Approve / Edit / Reject, and posts the approved text in the announcement
channel. Nothing is posted without an admin's click, and nothing once the day's races started.

Claude only words the facts collected here; without Claude a plain template is used.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from google.api_core.exceptions import AlreadyExists

from services import predictor_service as ps
from services.division_agent import assess as assess_mod
from services.division_agent import league_tools as lt

logger = logging.getLogger(__name__)

COLLECTION = "race_announcements"
MAX_TEXT = 2000  # one Discord message
MENTION = "@everyone"  # once in every draft, inside a sentence; an admin can remove it with Edit
DRAFT_HOUR = 9  # Copenhagen time; earlier for a morning race, so there is time to approve
LEAD_TIME = timedelta(hours=3)
# `drafting` claims the day, so a slow Claude call never gives two drafts. A claim this old
# belongs to a crashed request and is taken over.
CLAIM_TIMEOUT = timedelta(minutes=10)
MAX_TOKENS = 16000  # adaptive thinking counts against it (see chat.MAX_TOKENS)

_WEEKDAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
_MONTHS = ("januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september",
           "oktober", "november", "december")

SYSTEM_PROMPT = """Du skriver løbsdagens opslag til annonceringskanalen på Discord for DCU E-serien, en dansk
Zwift-liga. Du får fakta om dagens løb som JSON og svarer kun med selve opslaget.

- Skriv på naturligt dansk: venligt, kort og konkret, højst ca. 120 ord. Få emojis.
- Brug Discord-markdown: en fed overskrift, en eller to indledende sætninger og derefter en kort punktliste med
  de praktiske oplysninger (starttid, verden og rute, distance, højdemeter, omgange, spurter/stigninger).
- Brug KUN oplysninger fra JSON'en. Opfind ikke noget om ruten, vejret, favoritter, præmier eller regler, og
  udelad det, der mangler. Skriv tal, tider og navne præcis som de står.
- "segmenter" er ligaens pointsegmenter undervejs. Nævn kun forskelle mellem startgrupper, hvis der er nogen.
- Hvis "taellerISaesonen" er false, er løbet et særløb, som ikke tæller i sæsonstillingen.
- Nævn kun antal tilmeldte, hvis tallet står der. Skriv ikke, om tilmeldingen er åben eller lukket.
- Slut med linket til løbskalenderen, skrevet som en ren URL.
- Skriv @everyone præcis én gang, som en naturlig del af en sætning (for eksempel "Så er der løb i aften,
  @everyone"). Opslaget må ikke begynde med @everyone, og det må ikke stå alene på en linje. Brug ingen andre
  omtaler."""

ADJUST_PROMPT = SYSTEM_PROMPT + """

Opslaget er allerede skrevet, og en admin vil have det ændret. Du får fakta, det nuværende opslag og adminens
ønske. Svar kun med hele det ændrede opslag.
- Ret det, adminen beder om, og lad resten stå så uændret som muligt.
- Adminens ønske går forud for reglerne ovenfor, også om længde og @everyone. Oplysninger, som adminen selv
  giver, må bruges, men opfind ikke andet."""
# The bot waits two minutes for an answer, so a rewrite must be done (or given up) before that.
ADJUST_TIMEOUT = 50
MAX_INSTRUCTION = 1000


class AnnouncementError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _time(dt: datetime) -> str:
    return dt.astimezone(lt._CPH).strftime("%H.%M")


def _clock(value: Any) -> str | None:
    """A category's own start time ("19:00" or a local ISO string) as "19.00"."""
    text = str(value or "").strip()
    when = lt._parse_date(text) if "T" in text else None
    return (_time(when) if when else text.replace(":", ".")) or None


def _dt(value: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _number(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return f"{round(value, 1):g}".replace(".", ",")


# --- facts ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _world_names() -> dict[str, str]:
    path = Path(__file__).resolve().parent.parent / "data" / "worldlist.json"
    with open(path, encoding="utf-8") as f:
        return {str(w.get("stringId")): str(w.get("name")) for w in json.load(f)}


def world_name(map_id: Any) -> str | None:
    if not map_id:
        return None
    return _world_names().get(str(map_id)) or str(map_id).title()


def _segments(sprints: Any) -> list[str]:
    """Unique segment names in ride order; "(x2)" when a segment counts more than once."""
    counts: dict[str, int] = {}
    for s in sprints or []:
        if isinstance(s, dict) and s.get("name"):
            name = str(s["name"])
            counts[name] = counts.get(name, 0) + 1
    return [f"{n} (x{c})" if c > 1 else n for n, c in counts.items()]


def _laps(*values: Any) -> int | None:
    return next((int(v) for v in values if isinstance(v, (int, float)) and v > 0), None)


def _groups(race: dict) -> list[dict]:
    """Start groups with their own laps, start time and segments, for every event mode."""
    mode = str(race.get("eventMode") or "single")
    out = []
    if mode == "grouped":
        for g in race.get("raceGroups") or []:
            if not isinstance(g, dict):
                continue
            cats = [c for c in g.get("categories") or [] if isinstance(c, dict)]
            own = {(_laps(c.get("laps"), g.get("laps"), race.get("laps")),
                    tuple(_segments(c.get("sprints")) or _segments(g.get("sprints")))) for c in cats}
            if len(own) > 1:  # divisions in the group ride different races
                for c in cats:
                    out.append({"navn": c.get("category"),
                                "omgange": _laps(c.get("laps"), g.get("laps"), race.get("laps")),
                                "segmenter": _segments(c.get("sprints")) or _segments(g.get("sprints"))})
            else:
                laps, segs = next(iter(own), (_laps(g.get("laps"), race.get("laps")),
                                              tuple(_segments(g.get("sprints")))))
                out.append({"navn": g.get("name"), "omgange": laps, "segmenter": list(segs)})
    elif mode == "multi":
        for c in race.get("eventConfiguration") or []:
            if isinstance(c, dict) and c.get("customCategory"):
                out.append({"navn": c["customCategory"], "start": _clock(c.get("startTime")),
                            "omgange": _laps(c.get("laps"), race.get("laps")),
                            "segmenter": _segments(c.get("sprints")) or _segments(race.get("sprints"))})
    return out


def _signup_count(db: Any, race_id: str) -> int | None:
    from services.race_signups import OPEN_SIGNUP_STATUSES  # imported lazily: it pulls in the app's db
    try:
        snaps = db.collection("races").document(race_id).collection("signups").stream()
        return sum(1 for s in snaps if (s.to_dict() or {}).get("status") in OPEN_SIGNUP_STATUSES) or None
    except Exception as exc:
        logger.warning("race announcement: could not count sign-ups for %s: %s", race_id, exc)
        return None


def race_facts(race_id: str, race: dict, when: datetime, *, event: str | None, signups: int | None) -> dict:
    from services.results.special_races import is_special_race

    groups = _groups(race)
    if event and str(race.get("name") or "").startswith(event):
        event = None  # the race name already says it
    facts: dict = {
        "navn": race.get("name"),
        "serie": event,
        "start": _time(when),
        "verden": world_name(race.get("map")),
        "rute": race.get("routeName"),
        "distanceKm": _number(race.get("totalDistance")),
        "hoejdemeter": _number(race.get("totalElevation")),
        "taellerISaesonen": not is_special_race(race),
        "tilmeldte": signups,
    }
    shared = {json.dumps({k: g.get(k) for k in ("start", "omgange", "segmenter")}) for g in groups}
    if len(shared) > 1:
        facts["startgrupper"] = [{k: v for k, v in g.items() if v} for g in groups]
    else:  # everybody rides the same race: say it once
        one = groups[0] if groups else {"omgange": _laps(race.get("laps")), "segmenter": _segments(race.get("sprints"))}
        if one.get("start"):
            facts["start"] = one["start"]
        facts["omgange"], facts["segmenter"] = one.get("omgange"), one.get("segmenter")
    return {k: v for k, v in facts.items() if v not in (None, "", [])}


def races_on(db: Any, day: date) -> list[tuple[str, dict, datetime]]:
    """Every race (also special events) on a Copenhagen date, by start time. `races.date` is a
    local ISO string, so one day is a string range."""
    rows = db.collection("races").where("date", ">=", day.isoformat()) \
        .where("date", "<", (day + timedelta(days=1)).isoformat()).stream()
    out = []
    for snap in rows:
        data = snap.to_dict() or {}
        when = lt._parse_date(data.get("date"))
        if when is not None:
            out.append((str(snap.id), data, when))
    return sorted(out, key=lambda r: r[2])


def collect_facts(db: Any, day: date, races: list[tuple[str, dict, datetime]]) -> dict:
    events = lt._stage_names(db, {str(d["stageRaceId"]) for _, d, _ in races if d.get("stageRaceId")})
    return {
        "dato": f"{_WEEKDAYS[day.weekday()]} den {day.day}. {_MONTHS[day.month - 1]}",
        "loeb": [race_facts(rid, d, when, event=events.get(str(d.get("stageRaceId"))) or None,
                            signups=_signup_count(db, rid)) for rid, d, when in races],
        "link": f"{lt.site_url()}/schedule",
    }


# --- text ----------------------------------------------------------------------------

def template(facts: dict) -> str:
    """Plain post used when Claude is not available."""
    lines = [f"🚴 **Løbsdag – {facts['dato']}**", f"Så er det tid til at køre løb, {MENTION}! Her er dagens program:"]
    for r in facts["loeb"]:
        title = " – ".join(str(x) for x in (r.get("serie"), r.get("navn")) if x)
        lines += ["", f"**{title}**" if title else "**Dagens løb**", f"- Start: kl. {r['start']}"]
        if r.get("rute") or r.get("verden"):
            lines.append("- Rute: " + ", ".join(x for x in (r.get("rute"), r.get("verden")) if x))
        size = [f"{r['distanceKm']} km" if r.get("distanceKm") else None,
                f"{r['hoejdemeter']} højdemeter" if r.get("hoejdemeter") else None,
                f"{r['omgange']} omgange" if (r.get("omgange") or 0) > 1 else None]
        if any(size):
            lines.append("- " + " · ".join(s for s in size if s))
        if r.get("segmenter"):
            lines.append("- Segmenter: " + ", ".join(r["segmenter"]))
        for g in r.get("startgrupper") or []:
            parts = [f"kl. {g['start']}" if g.get("start") else None,
                     f"{g['omgange']} omg." if g.get("omgange") else None,
                     ", ".join(g.get("segmenter") or []) or None]
            lines.append(f"- {g.get('navn') or 'Startgruppe'}: " + " · ".join(p for p in parts if p))
        if r.get("tilmeldte"):
            lines.append(f"- Tilmeldte: {r['tilmeldte']}")
        if not r.get("taellerISaesonen"):
            lines.append("- Særløb: tæller ikke i sæsonstillingen")
    return "\n".join(lines + ["", f"Løbskalender: {facts['link']}"])


def _place_mention(text: str) -> str:
    """Claude's text with exactly one @everyone inside a sentence. When it is missing, repeated, or
    first in the post, a closing sentence carries it instead."""
    if text.count(MENTION) == 1 and not text.startswith(MENTION):
        return text
    text = re.sub(rf"[ ,]*{MENTION}", "", text).lstrip(" \n,.:!–-")
    return f"{text}\n\nVi ses på startstregen, {MENTION}!"


def _ask_claude(client: Any, model: str, system: str, payload: dict) -> tuple[str, dict]:
    res = client.messages.create(
        model=model, max_tokens=MAX_TOKENS, system=system,
        messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}])
    text = "\n".join(b.text for b in res.content if getattr(b, "type", None) == "text").strip()
    if res.stop_reason != "end_turn" or not text:
        raise ValueError(f"no usable text (stop_reason={res.stop_reason})")
    return text, {"inputTokens": int(getattr(res.usage, "input_tokens", 0) or 0),
                  "outputTokens": int(getattr(res.usage, "output_tokens", 0) or 0)}


def write_text(facts: dict, *, model: str, client: Any) -> tuple[str, str | None, dict | None]:
    """`(text, model, usage)`; falls back to the template on any failure."""
    fallback = template(facts)[:MAX_TEXT]
    if client is None:
        return fallback, None, None
    try:
        text, usage = _ask_claude(client, model, SYSTEM_PROMPT, facts)
        text = _place_mention(text)
        if facts["link"] not in text:
            text += f"\n\n{facts['link']}"
        if len(text) > MAX_TEXT:
            raise ValueError(f"text too long ({len(text)})")
    except Exception as exc:
        logger.warning("race announcement: Claude failed, using the template: %s", exc)
        return fallback, None, None
    return text, model, usage


# --- drafting, relaying, deciding ------------------------------------------------------

def _change(db: Any, ref: Any, decide_update: Callable[[dict], dict]) -> dict:
    """Read, check and write as one step (a Firestore transaction when available), so no request
    overwrites what another just did. `decide_update` gets the stored doc and returns the fields to
    write, or raises `AnnouncementError` to leave it alone. Returns the doc after the change."""
    def run(snap: Any, write: Callable[[dict], Any]) -> dict:
        if not getattr(snap, "exists", False):
            raise AnnouncementError("Not found", 404)
        doc = snap.to_dict() or {}
        update = decide_update(doc)
        write(update)
        return {**doc, **update}

    if hasattr(db, "transaction"):
        from firebase_admin import firestore

        @firestore.transactional
        def _run(tx):
            return run(ref.get(transaction=tx), lambda update: tx.update(ref, update))

        return _run(db.transaction())
    return run(ref.get(), ref.update)


def _while_drafting(db: Any, ref: Any, claimed_at: str | None, update: dict) -> bool:
    """Write only while the day is still held by the claim made at `claimed_at`."""
    def check(doc: dict) -> dict:
        if doc.get("status") != "drafting" or doc.get("createdAt") != claimed_at:
            raise AnnouncementError("Taken over by another request", 409)
        return update

    try:
        _change(db, ref, check)
        return True
    except AnnouncementError:
        return False


def _claim(db: Any, ref: Any, claim: dict, stale: dict | None) -> bool:
    if stale is not None:  # a crashed (or very slow) request's claim
        return _while_drafting(db, ref, stale.get("createdAt"), claim)
    try:
        ref.create(claim)
        return True
    except AlreadyExists:
        return False


def _draft(db: Any, ref: Any, day: date, now: datetime, existing: dict | None,
           client_factory: Callable[[], Any]) -> dict | None:
    races = [r for r in races_on(db, day) if r[2] > now]
    if not races:
        return None
    nine = lt._CPH.localize(datetime(day.year, day.month, day.day, DRAFT_HOUR))
    if now < min(nine, races[0][2] - LEAD_TIME):
        return None
    doc = {"id": day.isoformat(), "status": "drafting", "createdAt": now.isoformat(),
           "raceIds": [rid for rid, _, _ in races], "lastStartAt": races[-1][2].isoformat()}
    if not _claim(db, ref, doc, existing):
        return None
    facts = collect_facts(db, day, races)
    try:
        client = client_factory()
    except Exception as exc:
        logger.warning("race announcement: no Claude client: %s", exc)
        client = None
    text, model, usage = write_text(facts, model=ps.division_agent_settings(db)["chatModel"], client=client)
    update = {"status": "pending", "draft": text, "model": model, "usage": usage,
              "title": ", ".join(str(r.get("navn") or "Løb") for r in facts["loeb"])}
    # Another request may have taken over a slow claim, and its draft may already be approved or posted.
    return {**doc, **update} if _while_drafting(db, ref, doc["createdAt"], update) else None


def pending_items(db: Any, now: datetime | None = None,
                  client_factory: Callable[[], Any] | None = None) -> list[dict]:
    """What the bot must post for today's race(s); writes the draft when it is due."""
    t = now or _now()
    day = t.astimezone(lt._CPH).date()
    ref = db.collection(COLLECTION).document(day.isoformat())
    snap = ref.get()
    doc = (snap.to_dict() or {}) if getattr(snap, "exists", False) else None
    stale = doc is not None and doc.get("status") == "drafting" and \
        t - (_dt(doc.get("createdAt")) or t) > CLAIM_TIMEOUT
    if doc is None or stale:
        doc = _draft(db, ref, day, t, doc, client_factory or assess_mod.client_from_env)
    if not doc or _started(doc, t):
        return []
    if doc.get("status") == "pending" and not doc.get("adminMessageId"):
        return [{"kind": "announcement_draft", "id": doc["id"],
                 "announcement": {k: doc.get(k) for k in ("id", "title", "draft")}}]
    if _unposted(doc) and not doc.get("unconfirmedNotified"):
        return [{"kind": "announcement", "id": doc["id"], "text": doc.get("finalText"),
                 "claimed": bool(doc.get("postClaimedAt"))}]
    return []


def _unposted(doc: dict) -> bool:
    return doc.get("status") in ("approved", "edited") and not doc.get("announcementMessageId")


def claim_post(db: Any, item_id: str, now: datetime | None = None) -> None:
    """Taken once, right before the bot sends the public post (it pings everyone). A claim without
    a message id means the post may be out there, so no bot process ever sends it again."""
    t = now or _now()
    ref = db.collection(COLLECTION).document(str(item_id))

    def check(doc: dict) -> dict:
        if not _unposted(doc) or doc.get("postClaimedAt") or _started(doc, t):
            raise AnnouncementError("This announcement can't be posted (again)", 409)
        return {"postClaimedAt": t.isoformat()}

    _change(db, ref, check)


def release_post(db: Any, item_id: str) -> None:
    """Discord refused the post, so it is certain that nothing went out: it may be tried again."""
    ref = db.collection(COLLECTION).document(str(item_id))
    _change(db, ref, lambda _doc: {"postClaimedAt": None})


def _started(doc: dict, now: datetime) -> bool:
    last = _dt(doc.get("lastStartAt"))
    return last is not None and last <= now


def _check_pending(doc: dict) -> None:
    if doc.get("status") != "pending":
        raise AnnouncementError("This announcement has already been handled", 409)


def adjust(db: Any, item_id: str, instruction: str, *, adjusted_by: str, text: str | None = None,
           now: datetime | None = None, client_factory: Callable[[], Any] | None = None) -> dict:
    """Claude rewrites the draft (`text`: as the admin saw it) as instructed. It stays a draft; on
    any failure the current draft is kept."""
    t = now or _now()
    ref = db.collection(COLLECTION).document(str(item_id))
    snap = ref.get()
    if not getattr(snap, "exists", False):
        raise AnnouncementError("Not found", 404)
    doc = snap.to_dict() or {}
    _check_pending(doc)
    if _started(doc, t):
        raise AnnouncementError("The race has already started", 409)
    wish = (instruction or "").strip()
    if not wish:
        raise AnnouncementError("Write what should be changed")
    if len(wish) > MAX_INSTRUCTION:
        raise AnnouncementError(f"The instruction can be at most {MAX_INSTRUCTION} characters")
    day = date.fromisoformat(str(doc["id"]))
    facts = collect_facts(db, day, [r for r in races_on(db, day) if r[0] in (doc.get("raceIds") or [])])
    try:
        client = (client_factory or assess_mod.client_from_env)()
        if client is None:
            raise ValueError("no Claude client")
        model = ps.division_agent_settings(db)["chatModel"]
        new, usage = _ask_claude(client.with_options(timeout=ADJUST_TIMEOUT, max_retries=1), model, ADJUST_PROMPT,
                                 {"fakta": facts, "opslag": text or doc.get("draft"), "oenske": wish})
    except Exception as exc:
        logger.warning("race announcement: adjusting failed: %s", exc)
        raise AnnouncementError("Claude could not rewrite the draft. It is unchanged: try again, or use Edit.", 502)
    if len(new) > MAX_TEXT:
        raise AnnouncementError(f"The rewritten text was too long (over {MAX_TEXT} characters). The draft is "
                                "unchanged: ask for a shorter one.", 422)

    def apply(current: dict) -> dict:
        _check_pending(current)  # decided while Claude was writing: leave it alone
        return {"draft": new, "model": model, "usage": usage, "adjustedBy": adjusted_by, "lastInstruction": wish}

    return _change(db, ref, apply)


def decide(db: Any, item_id: str, action: str, *, decided_by: str, text: str | None = None,
           now: datetime | None = None) -> dict:
    """approve | edit (with `text`) | reject. Approve takes the text the admin saw as `text`, so
    what is posted is always what was on the screen, also if the draft was adjusted meanwhile."""
    t = now or _now()
    ref = db.collection(COLLECTION).document(str(item_id))
    if action not in ("approve", "edit", "reject"):
        raise AnnouncementError("action must be approve, edit or reject")

    def apply(doc: dict) -> dict:
        _check_pending(doc)
        decision = {"decidedBy": decided_by, "decidedAt": t.isoformat()}
        if action == "reject":
            return {**decision, "status": "rejected"}
        if _started(doc, t):
            raise AnnouncementError("The race has already started, so nothing was posted", 409)
        final = str((text if action == "edit" else text or doc.get("draft")) or "").strip()
        if not final:
            raise AnnouncementError("Write the announcement text")
        if len(final) > MAX_TEXT:
            raise AnnouncementError(f"The announcement can be at most {MAX_TEXT} characters")
        return {**decision, "status": "edited" if action == "edit" else "approved", "finalText": final}

    return _change(db, ref, apply)
