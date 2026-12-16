"""Admin-channel embeds for proposals and reply drafts."""
from __future__ import annotations

import re

import discord

PENDING_COLOUR = discord.Colour.gold()
APPEAL_COLOUR = discord.Colour.blurple()
DONE_COLOUR = discord.Colour.dark_grey()
DIVISIONS_FIELD = "Divisions"

FLAG_TEXT = {
    "few_strava_rides": "few Strava rides",
    "implausible_wkg": "implausible W/kg",
    "no_weight": "no weight",
    "strava_zwift_disagree": "Strava and Zwift disagree",
    "no_power_data": "no power data",
    "assessment_disagrees": "Claude differs from the predictor",
    "appeal_not_supported": "the numbers do not support the request",
}
STATUS_TEXT = {
    "approved": "✅ Approved", "edited": "✏️ Edited", "rejected": "❌ Rejected",
    "superseded": "↪️ Superseded by a newer proposal", "sent": "✅ Sent", "pending": "Pending",
    "resolved": "✅ Solved",
}
UNANSWERED_COLOUR = discord.Colour.orange()


def _cut(text: str | None, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def md_safe(name: str | None) -> str:
    """Division names like "6. Division" would start a numbered list in Discord markdown."""
    return re.sub(r"^(\d+)\.", r"\1\\.", str(name or ""))


def placement_text(r: dict) -> str:
    if r.get("locked"):
        text = "🔒 Locked after racing (only a category transfer moves the rider)"
    elif r.get("assignedFrom") == "admin":
        text = f"✋ Placed by hand by an admin ({md_safe(r.get('holdCategory'))})"
    elif r.get("assignedFrom") == "predicted":
        text = f"Held from a predicted vELO ({md_safe(r.get('holdCategory'))})"
    elif r.get("assignedFrom"):
        text = f"Held manually ({md_safe(r.get('holdCategory'))}, {r['assignedFrom']})"
    else:
        text = "Assigned automatically from vELO"
    if r.get("selfSelected") and not r.get("locked"):
        text += f" · self-selected {md_safe(r['selfSelected'])}"
    return text


def proposal_embed(p: dict) -> discord.Embed:
    appeal = p.get("origin") == "appeal"
    requested = p.get("origin") == "admin"
    kind = ("Appeal" if appeal else f"Move requested by {p.get('requestedBy') or 'an admin'}" if requested
            else "Division proposal")
    title = f"{kind}: {p.get('name') or p.get('zwiftId')}"
    lines = [f"**{md_safe(p.get('currentCategory')) or 'No division'} → "
             f"{md_safe(p.get('proposedCategory')) or 'needs a manual look'}**"]
    rider = p.get("rider")
    if rider:
        lines.append(f"vELO {rider.get('velo') or '—'} · max30 {rider.get('max30') or '—'}")
        lines.append(placement_text(rider))
    if p.get("predictedVelo") is not None:
        lines.append(f"Predicted vELO {p['predictedVelo']} from {p.get('source')}"
                     + (f" · {p['confidence']} confidence" if p.get("confidence") else ""))
    if p.get("suggestedCategory") and p.get("suggestedCategory") != p.get("proposedCategory"):
        lines.append(f"The predictor suggests {md_safe(p['suggestedCategory'])}.")
    rides = p.get("stravaRides") or {}
    if rides.get("activityCount") is not None:
        split = (f" ({rides.get('indoorCount')} indoor, {rides.get('outdoorCount')} outdoor)"
                 if rides.get("indoorCount") is not None else "")
        lines.append(f"Strava: {rides['activityCount']} rides in {rides.get('days') or 90} days{split}")
    embed = discord.Embed(title=_cut(title, 250), description=_cut("\n".join(lines), 4000),
                          colour=APPEAL_COLOUR if appeal else PENDING_COLOUR)
    if appeal:
        asked = f" for {p['requestedCategory']}" if p.get("requestedCategory") else ""
        embed.add_field(name=f"Rider asks{asked}", value=_cut(p.get("riderStatement") or "—", 1000), inline=False)
    if p.get("divisions"):
        # Read back by Edit, so the division names are known after a restart too.
        embed.add_field(name=DIVISIONS_FIELD, value=_cut(", ".join(md_safe(d) for d in p["divisions"]), 1000),
                        inline=False)
    if p.get("flags"):
        embed.add_field(name="Flags", value=_cut(", ".join(FLAG_TEXT.get(f, f) for f in p["flags"]), 1000),
                        inline=False)
    if p.get("adminRationale"):
        embed.add_field(name="Rationale", value=_cut(p["adminRationale"], 1000), inline=False)
    preview = p.get("movePreview") or {}
    if p.get("locked") and (preview.get("message") or preview.get("error")):
        embed.add_field(name="Mid-season transfer", value=_cut(preview.get("message") or preview.get("error"), 1000),
                        inline=False)
    embed.set_footer(text=f"Zwift ID {p.get('zwiftId')} · proposal {p.get('id')}")
    return embed


DRAFT_MAX = 4000  # a modal text input holds at most 4000 characters


def draft_embed(d: dict) -> discord.Embed:
    # The draft is the description (up to 4096 characters), not a field (1024), so Edit can
    # prefill the whole answer from the post, also after a restart.
    embed = discord.Embed(title=_cut(f"Reply to {d.get('name') or d.get('zwiftId')}", 250),
                          description=_cut(d.get("draft") or "—", DRAFT_MAX), colour=PENDING_COLOUR)
    embed.add_field(name="Rider wrote", value=_cut(d.get("question") or "—", 1000), inline=False)
    if d.get("proposalId"):
        embed.add_field(name="Appeal", value="An appeal was filed with this message (see its own post).",
                        inline=False)
    embed.set_footer(text=f"Thread {d.get('threadId')} · draft {d.get('id')}")
    return embed


ANNOUNCEMENT_MAX = 2000  # posted as one Discord message


def announcement_embed(a: dict, channel_id: int) -> discord.Embed:
    """The race-day post as a draft; the description is the whole text, read back by Edit."""
    embed = discord.Embed(title=_cut(f"Race-day post: {a.get('title') or a.get('id')}", 250),
                          description=_cut(a.get("draft") or "—", ANNOUNCEMENT_MAX), colour=PENDING_COLOUR)
    embed.add_field(name="Posts in", value=f"<#{channel_id}>", inline=False)
    embed.set_footer(text=f"Nothing is posted before an admin approves · {a.get('id')}")
    return embed


def unconfirmed_text(channel_id: int) -> str:
    return (f"⚠️ I can't confirm that the approved race-day post reached <#{channel_id}>. Please check the channel. "
            "I won't send it again, so nobody is pinged twice: if it is missing, post it by hand.")


def thread_url(guild_id: int | str | None, thread_id: int | str | None) -> str | None:
    return f"https://discord.com/channels/{guild_id}/{thread_id}" if guild_id and thread_id else None


def unanswered_embed(u: dict, guild_id: int | str | None = None) -> discord.Embed:
    """A question the help bot could not answer: reply in the thread, then fix the gap at its source."""
    embed = discord.Embed(title="Unanswered question", description=_cut(u.get("question") or "—", DRAFT_MAX),
                          colour=UNANSWERED_COLOUR)
    if u.get("missing"):
        embed.add_field(name="Missing", value=_cut(u["missing"], 1000), inline=False)
    url = thread_url(u.get("guildId") or guild_id, u.get("threadId"))
    if url:
        embed.add_field(name="Thread", value=f"[Open the rider's thread]({url})", inline=False)
    embed.set_footer(text=f"Reply in the thread, then fix the source (settings, news, Code of Conduct, site text) "
                          f"· {u.get('id')}")
    return embed


def decided(embed: discord.Embed | None, status: str, by: str | None = None,
            detail: str | None = None) -> discord.Embed:
    """The posted embed, marked as decided."""
    out = embed.copy() if embed is not None else discord.Embed()
    out.colour = DONE_COLOUR
    text = STATUS_TEXT.get(status, status) + (f" by {by}" if by else "") + (f" · {detail}" if detail else "")
    out.add_field(name="Decision", value=_cut(text, 1000), inline=False)
    return out
