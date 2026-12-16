"""Race-day announcement: when it is drafted, what it says, and that only an approval posts it."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from services import race_announcements as ra
from tests.test_discord_chat import Db, FakeClaude, _reply, chat_db, client  # noqa: F401

KOM = {"name": "Brooklyn Bridge KOM", "lap": 1}
SPRINT = {"name": "Manhattan Sprint Reverse", "lap": 1}
# 19:00 in Copenhagen is 18:00 UTC in December.
MORNING = datetime(2026, 12, 16, 8, 30, tzinfo=timezone.utc)


def _race(**kw):
    group = {"laps": None, "sprints": [KOM, SPRINT]}
    return {"name": "Stage 7", "date": "2026-12-16T19:00", "map": "NEWYORK", "routeName": "Stay Puft Pursuit",
            "laps": 1, "totalDistance": 32, "totalElevation": 416, "eventMode": "grouped", "stageRaceId": "tour",
            "eventSecret": "hush", "raceGroups": [
                {**group, "name": "Division 1-3", "eventSecret": "hush",
                 "categories": [{"category": "1. Division", "sprints": []}]},
                {**group, "name": "Division 4-6", "categories": [{"category": "4. Division", "sprints": []}]}], **kw}


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(ra.ps, "division_agent_settings", lambda _db: {"chatModel": "claude-x"})
    monkeypatch.setattr(ra.lt, "FRONTEND_URL", "https://liga.example")
    d = Db()
    d.store["races/r7"] = _race()
    d.store["races/r8"] = _race(name="Stage 8", date="2026-12-17T19:00")
    d.store["stageRaces/tour"] = {"name": "DCU Ligaen"}
    d.store["races/r7/signups/1"] = {"status": "registered"}
    d.store["races/r7/signups/2"] = {"status": "pending"}
    d.store["races/r7/signups/3"] = {"status": "held"}
    return d


def _items(db, now=MORNING, claude=None):
    return ra.pending_items(db, now, client_factory=lambda: claude)


def test_the_template_has_the_race_facts(db):
    [item] = _items(db)
    assert item["kind"] == "announcement_draft" and item["id"] == "2026-12-16"
    text = item["announcement"]["draft"]
    assert "køre løb, @everyone!" in text and text.count("@everyone") == 1
    for part in ("onsdag den 16. december", "DCU Ligaen – Stage 7", "kl. 19.00", "Stay Puft Pursuit, New York",
                 "32 km · 416 højdemeter", "Brooklyn Bridge KOM, Manhattan Sprint Reverse", "Tilmeldte: 2",
                 "https://liga.example/schedule"):
        assert part in text
    assert "Stage 8" not in text and "omgange" not in text and "Division 1-3" not in text


def test_claude_gets_no_secrets_and_writes_once(db):
    claude = FakeClaude([_reply("**Løbsdag!** Så er der løb, @everyone. Start kl. 19.00")])
    [item] = _items(db, claude=claude)
    assert item["announcement"]["draft"] == \
        "**Løbsdag!** Så er der løb, @everyone. Start kl. 19.00\n\nhttps://liga.example/schedule"
    assert "hush" not in str(claude.calls)
    assert _items(db, claude=claude) == [item]  # asked again: the stored draft, no new call
    assert len(claude.calls) == 1


@pytest.mark.parametrize("reply", [
    "Løb i dag", "@everyone Løb i dag", "@everyone\nLøb i dag, @everyone", "@everyone, Løb i dag"])
def test_a_missing_or_leading_mention_moves_to_the_closing_sentence(db, reply):
    draft = _items(db, claude=FakeClaude([_reply(reply)]))[0]["announcement"]["draft"]
    assert draft == "Løb i dag\n\nVi ses på startstregen, @everyone!\n\nhttps://liga.example/schedule"


@pytest.mark.parametrize("reply", ["", "x" * 2100])
def test_an_unusable_reply_falls_back_to_the_template(db, reply):
    [item] = _items(db, claude=FakeClaude([_reply(reply)]))
    assert "Stay Puft Pursuit" in item["announcement"]["draft"]
    assert db.store["race_announcements/2026-12-16"]["model"] is None


@pytest.mark.parametrize("now,due", [
    (datetime(2026, 12, 16, 7, 59, tzinfo=timezone.utc), False),  # 08:59
    (datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc), True),
    (datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc), False),  # started
    (datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc), False),  # the day before
])
def test_drafted_from_nine_until_the_start(db, now, due):
    assert bool(_items(db, now)) is due


def test_a_morning_race_is_drafted_three_hours_before(db):
    db.store["races/r7"]["date"] = "2026-12-16T10:00"
    assert not _items(db, datetime(2026, 12, 16, 5, 59, tzinfo=timezone.utc))
    assert _items(db, datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc))


def test_one_draft_covers_every_race_that_day_and_marks_a_special_race(db):
    db.store["races/sp"] = _race(name="Nytårscup", date="2026-12-16T20:00", special={"eventId": "x"})
    [item] = _items(db)
    assert "Stage 7" in item["announcement"]["draft"] and "Nytårscup" in item["announcement"]["draft"]
    assert item["announcement"]["draft"].count("tæller ikke") == 1


def test_the_series_is_not_repeated_when_the_race_name_has_it(db):
    db.store["races/r7"]["name"] = "DCU Ligaen – Afdeling 1"
    assert "**DCU Ligaen – Afdeling 1**" in _items(db)[0]["announcement"]["draft"]


def test_different_groups_are_listed_separately(db):
    db.store["races/r7"]["raceGroups"][0]["laps"] = 3
    text = _items(db)[0]["announcement"]["draft"]
    assert "Division 1-3: 3 omg. · Brooklyn" in text and "Division 4-6: 1 omg." in text


def test_multi_mode_uses_the_category_start_times(db):
    db.store["races/r7"].update(eventMode="multi", eventConfiguration=[
        {"customCategory": "Gold", "startTime": "19:00"}, {"customCategory": "Silver", "startTime": "19:15"}])
    text = _items(db)[0]["announcement"]["draft"]
    assert "Gold: kl. 19.00" in text and "Silver: kl. 19.15" in text


def test_a_claimed_day_is_left_alone_until_the_claim_is_stale(db):
    db.store["race_announcements/2026-12-16"] = {"id": "2026-12-16", "status": "drafting",
                                                 "createdAt": MORNING.isoformat()}
    assert _items(db, MORNING + timedelta(minutes=2)) == []
    assert len(_items(db, MORNING + timedelta(minutes=11))) == 1


@pytest.mark.parametrize("posted", [False, True])
def test_a_slow_request_never_overwrites_the_draft_that_took_over(db, posted):
    key = "race_announcements/2026-12-16"

    class Slow(FakeClaude):
        """While this request waits for Claude, another takes over and an admin approves its draft."""

        def create(self, **kw):
            later = MORNING + timedelta(minutes=11)
            assert len(_items(db, later, FakeClaude([_reply("Hurtig, @everyone.")]))) == 1
            ra.decide(db, "2026-12-16", "approve", decided_by="a", now=later)
            if posted:
                ra.claim_post(db, "2026-12-16", later)
                db.store[key].update(adminMessageId="1", announcementMessageId="2")
            self.after = dict(db.store[key])
            return super().create(**kw)

    slow = Slow([_reply("Langsom, @everyone.")])
    assert _items(db, claude=slow) == []
    assert db.store[key] == slow.after and slow.after["status"] == "approved"
    assert "Hurtig" in slow.after["finalText"]


def test_a_stale_claim_is_taken_over_by_one_request_only(db):
    old = {"id": "2026-12-16", "status": "drafting", "createdAt": MORNING.isoformat()}
    ref = db.collection(ra.COLLECTION).document("2026-12-16")
    ref.set(old)
    first, second = ({**old, "createdAt": f"2026-12-16T09:0{n}:00+00:00"} for n in (1, 2))
    assert ra._claim(db, ref, first, old) is True
    assert ra._claim(db, ref, second, old) is False  # read the same stale doc a moment later
    assert db.store["race_announcements/2026-12-16"]["createdAt"] == first["createdAt"]


def test_approved_text_is_offered_until_posted_or_started(db):
    _items(db)
    with pytest.raises(ra.AnnouncementError):
        ra.decide(db, "2026-12-16", "edit", decided_by="a", text="x" * 2001, now=MORNING)
    out = ra.decide(db, "2026-12-16", "edit", decided_by="discord:A", text=" Ny tekst ", now=MORNING)
    assert (out["status"], out["finalText"]) == ("edited", "Ny tekst")
    assert _items(db) == [{"kind": "announcement", "id": "2026-12-16", "text": "Ny tekst", "claimed": False}]
    assert _items(db, MORNING + timedelta(hours=10)) == []  # the race has started
    with pytest.raises(ra.AnnouncementError) as e:
        ra.decide(db, "2026-12-16", "approve", decided_by="b", now=MORNING)
    assert e.value.status_code == 409


class AdjustClaude(FakeClaude):
    def with_options(self, **_kw):
        return self


def _adjust(db, claude, wish="Kortere", **kw):
    return ra.adjust(db, "2026-12-16", wish, adjusted_by="discord:A", now=MORNING,
                     client_factory=lambda: claude, **kw)


def test_adjust_rewrites_the_draft_without_posting(db):
    _items(db)
    claude = AdjustClaude([_reply("Kort opslag uden omtale")])
    out = _adjust(db, claude, "Kortere, og fjern omtalen", text="Det viste opslag")
    assert out["draft"] == "Kort opslag uden omtale"  # the admin's wish wins: no mention is put back
    sent = claude.calls[0]["messages"][0]["content"]
    assert "fjern omtalen" in sent and "Det viste opslag" in sent and "Stay Puft Pursuit" in sent
    assert "hush" not in sent
    doc = db.store["race_announcements/2026-12-16"]
    assert (doc["status"], doc["draft"]) == ("pending", "Kort opslag uden omtale")
    _adjust(db, AdjustClaude([_reply("Igen")]))
    assert ra.decide(db, "2026-12-16", "approve", decided_by="a", now=MORNING)["finalText"] == "Igen"
    with pytest.raises(ra.AnnouncementError) as e:
        _adjust(db, AdjustClaude([_reply("For sent")]))
    assert e.value.status_code == 409


@pytest.mark.parametrize("claude,status", [
    (None, 502), (AdjustClaude([]), 502), (AdjustClaude([_reply("")]), 502), (AdjustClaude([_reply("x" * 2001)]), 422)])
def test_a_failed_adjustment_keeps_the_draft(db, claude, status):
    before = _items(db)[0]["announcement"]["draft"]
    with pytest.raises(ra.AnnouncementError) as e:
        _adjust(db, claude)
    assert e.value.status_code == status
    assert db.store["race_announcements/2026-12-16"]["draft"] == before


def test_a_decision_made_while_claude_writes_wins(db):
    _items(db)

    class Slow(AdjustClaude):
        def create(self, **kw):
            ra.decide(db, "2026-12-16", "reject", decided_by="b", now=MORNING)
            return super().create(**kw)

    with pytest.raises(ra.AnnouncementError):
        _adjust(db, Slow([_reply("Ny")]))
    assert db.store["race_announcements/2026-12-16"]["status"] == "rejected"


def test_approve_posts_the_text_the_admin_saw(db):
    _items(db)
    _adjust(db, AdjustClaude([_reply("Ændret af en anden")]))
    out = ra.decide(db, "2026-12-16", "approve", decided_by="a", text="Det viste", now=MORNING)
    assert (out["status"], out["finalText"]) == ("approved", "Det viste")


def test_the_public_post_is_claimed_once(db):
    _items(db)
    with pytest.raises(ra.AnnouncementError):
        ra.claim_post(db, "2026-12-16", MORNING)  # not approved yet
    ra.decide(db, "2026-12-16", "approve", decided_by="a", now=MORNING)
    ra.claim_post(db, "2026-12-16", MORNING)
    with pytest.raises(ra.AnnouncementError) as e:
        ra.claim_post(db, "2026-12-16", MORNING)
    assert e.value.status_code == 409
    assert _items(db)[0]["claimed"] is True  # a restarted bot learns that it may be out already
    ra.release_post(db, "2026-12-16")  # Discord refused it
    assert _items(db)[0]["claimed"] is False
    ra.claim_post(db, "2026-12-16", MORNING)
    db.store["race_announcements/2026-12-16"]["unconfirmedNotified"] = True
    assert _items(db) == []


def test_no_approval_after_the_start_but_reject_still_works(db):
    _items(db)
    late = MORNING + timedelta(hours=10)
    with pytest.raises(ra.AnnouncementError):
        ra.decide(db, "2026-12-16", "approve", decided_by="a", now=late)
    assert ra.decide(db, "2026-12-16", "reject", decided_by="a", now=late)["status"] == "rejected"
    assert _items(db) == []  # never redrafted


def test_bot_api_round_trip(client):  # noqa: F811
    http, cdb, _ = client
    H = {"X-Bot-Token": "s3cret"}
    soon = datetime.now(timezone.utc) + timedelta(hours=2)
    day = ra._now().astimezone(ra.lt._CPH).date().isoformat()
    cdb.store[f"race_announcements/{day}"] = {"id": day, "status": "pending", "draft": "Hej", "title": "T",
                                              "lastStartAt": soon.isoformat()}

    def kinds():
        return [i["kind"] for i in http.get("/bot/pending", headers=H).get_json()["items"]]

    def ack(kind):
        return http.post("/bot/ack", headers=H, json={"kind": kind, "id": day, "messageId": "5"}).status_code

    url = f"/bot/announcements/{day}/decision"
    assert kinds() == ["announcement_draft"] and ack("announcement_draft") == 200 and kinds() == []
    assert http.post(url, json={"action": "approve"}).status_code == 403
    adjust = f"/bot/announcements/{day}/adjust"
    assert http.post(adjust, json={"instruction": "x"}).status_code == 403
    assert http.post(adjust, headers=H, json={"instruction": " "}).status_code == 400
    assert http.post(adjust, headers=H, json={"instruction": "x"}).status_code == 502  # no Claude here
    res = http.post(url, headers=H, json={"action": "approve", "discordUser": "A"})
    assert res.get_json()["announcement"]["finalText"] == "Hej"
    claim = f"/bot/announcements/{day}/claim"
    assert http.post(claim).status_code == 403
    assert [http.post(claim, headers=H).status_code for _ in range(2)] == [200, 409]
    assert http.post(f"/bot/announcements/{day}/release", headers=H).status_code == 200
    assert http.post(claim, headers=H).status_code == 200
    assert kinds() == ["announcement"] and ack("announcement") == 200 and kinds() == []
    assert http.post(url, headers=H, json={"action": "reject"}).status_code == 409
    assert http.post("/bot/announcements/x/decision", headers=H, json={"action": "reject"}).status_code == 404
