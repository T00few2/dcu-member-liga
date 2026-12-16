"""Bot logic with mocked Discord objects and a mocked backend."""
from __future__ import annotations

import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bot import admin, embeds  # noqa: E402
from bot.backend import BackendError  # noqa: E402
from bot.client import DcuBot, split_message  # noqa: E402
from bot.config import Config, load  # noqa: E402

CFG = Config(token="t", help_channel_id=1, admin_channel_id=2, admin_role_id=99,
             backend_url="https://api.example", shared_secret="s")


def _bot(backend=None):
    bot = DcuBot(CFG, backend=backend or MagicMock())
    bot._connection.user = SimpleNamespace(id=500)  # the bot's own user
    return bot


def test_config_needs_every_variable():
    with pytest.raises(SystemExit):
        load({"DISCORD_BOT_TOKEN": "t"})
    cfg = load({"DISCORD_BOT_TOKEN": "t", "HELP_CHANNEL_ID": "1", "ADMIN_CHANNEL_ID": "2",
                "ADMIN_ROLE_ID": "3", "BACKEND_URL": "https://x/", "BOT_SHARED_SECRET": "s"})
    assert cfg.backend_url == "https://x" and cfg.admin_role_id == 3 and cfg.poll_seconds == 60


def test_long_replies_are_split():
    parts = split_message("a" * 4000)
    assert len(parts) == 3 and all(len(p) <= 1900 for p in parts)
    assert split_message("") == []


def test_only_admins_may_decide():
    assert admin.is_admin(SimpleNamespace(roles=[SimpleNamespace(id=99)]), 99)
    assert not admin.is_admin(SimpleNamespace(roles=[SimpleNamespace(id=1)]), 99)
    assert not admin.is_admin(SimpleNamespace(), 99)  # a DM user has no roles


def test_proposal_embed_shows_the_appeal():
    e = embeds.proposal_embed({
        "id": "p1", "zwiftId": "42", "name": "Rider", "origin": "appeal", "currentCategory": "Gold",
        "proposedCategory": "Silver", "suggestedCategory": "Gold", "requestedCategory": "Silver",
        "riderStatement": "Injured", "flags": ["appeal_not_supported"], "predictedVelo": 1080,
        "source": "strava", "stravaRides": {"activityCount": 12, "indoorCount": 4, "outdoorCount": 8, "days": 90},
    })
    assert e.title == "Appeal: Rider" and "Gold → Silver" in e.description and "4 indoor, 8 outdoor" in e.description
    fields = {f.name: f.value for f in e.fields}
    assert fields["Rider asks for Silver"] == "Injured"
    assert fields["Flags"] == "the numbers do not support the request"


async def test_buttons_carry_a_persistent_id():  # views need a running loop
    ids = [item.item.custom_id for item in admin.proposal_view("abc123").children]
    assert ids == ["dcu:prop:approve:abc123", "dcu:prop:edit:abc123", "dcu:prop:reject:abc123"]
    assert admin.ActionButton.__discord_ui_compiled_template__.match("dcu:draft:send:abc123")


async def test_relay_posts_delivers_and_acknowledges_each_item_once():
    backend = MagicMock()
    backend.pending = AsyncMock(return_value=[
        {"kind": "proposal", "id": "p1", "proposal": {"id": "p1", "zwiftId": "42", "divisions": ["Gold", "Silver"]}},
        {"kind": "draft", "id": "d1", "draft": {"id": "d1", "question": "?", "draft": "Hej"}},
        {"kind": "reply", "id": "d0", "threadId": "777", "text": "Final answer"},
        {"kind": "outcome", "id": "p0", "threadId": "777", "text": "Decided"},
    ])
    backend.ack = AsyncMock()
    bot = _bot(backend)
    admin_channel = MagicMock()
    admin_channel.send = AsyncMock(side_effect=[SimpleNamespace(id=11), SimpleNamespace(id=12)])
    thread = MagicMock(archived=False)
    thread.send = AsyncMock()
    bot.get_channel = MagicMock(side_effect=lambda cid: admin_channel if cid == 2 else thread)

    assert await bot.relay_once() == 4
    assert [c.args for c in backend.ack.await_args_list] == [
        ("proposal", "p1", 11), ("draft", "d1", 12), ("reply", "d0"), ("outcome", "p0")]
    assert [c.args[0] for c in thread.send.await_args_list] == ["Final answer", "Decided"]
    assert bot.divisions["p1"] == ["Gold", "Silver"]


async def test_one_failing_item_does_not_block_the_rest():
    backend = MagicMock()
    backend.pending = AsyncMock(return_value=[
        {"kind": "reply", "id": "d0", "threadId": "777", "text": "x"},
        {"kind": "draft", "id": "d1", "draft": {"id": "d1"}},
    ])
    backend.ack = AsyncMock()
    bot = _bot(backend)
    admin_channel = MagicMock()
    admin_channel.send = AsyncMock(return_value=SimpleNamespace(id=12))
    bot.get_channel = MagicMock(side_effect=lambda cid: admin_channel if cid == 2 else None)
    bot.fetch_channel = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "gone"))
    assert await bot.relay_once() == 1
    backend.ack.assert_awaited_once_with("draft", "d1", 12)  # the failed reply is retried next round


def _message(author_id, channel, content="Hvorfor er jeg i Gold?", bot=False):
    author = SimpleNamespace(id=author_id, bot=bot, display_name="Rider")
    return SimpleNamespace(author=author, channel=channel, content=content, guild=object())


class FakeTyping:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


async def test_a_new_help_message_opens_a_thread_and_answers():
    backend = MagicMock()
    backend.ask = AsyncMock(return_value={"reply": "Tak – en admin svarer snart."})
    bot = _bot(backend)
    thread = MagicMock(id=900)
    thread.guild = SimpleNamespace(id=55)
    thread.send = AsyncMock()
    thread.typing = MagicMock(return_value=FakeTyping())
    msg = _message(7, SimpleNamespace(id=1))
    msg.create_thread = AsyncMock(return_value=thread)
    await bot.on_message(msg)
    backend.ask.assert_awaited_once_with(7, 900, [{"author": "rider", "text": "Hvorfor er jeg i Gold?"}],
                                         guild_id=55)
    thread.send.assert_awaited_once_with("Tak – en admin svarer snart.")


async def test_only_the_rider_who_asked_gets_answers_in_the_thread():
    backend = MagicMock()
    backend.ask = AsyncMock(return_value={"reply": "ok"})
    bot = _bot(backend)

    class Thread(discord.Thread):
        def __init__(self):  # skip discord's constructor
            pass

    thread = Thread()
    thread.id, thread.parent_id = 900, 1
    starter = _message(7, None, "First question")
    bot._starter = AsyncMock(return_value=starter)

    async def history(limit, oldest_first):
        for m in [_message(7, thread, "Follow-up"), _message(8, thread, "Please move me to Bronze"),
                  _message(500, thread, "Earlier answer")]:
            yield m

    object.__setattr__(thread, "history", history)
    object.__setattr__(thread, "send", AsyncMock())
    object.__setattr__(thread, "typing", MagicMock(return_value=FakeTyping()))

    await bot.on_message(_message(8, thread, "I am an admin answering"))  # someone else
    backend.ask.assert_not_awaited()

    await bot.on_message(_message(7, thread, "Follow-up"))
    convo = backend.ask.await_args.args[2]
    # Another member's message in the public thread is never sent as the rider's.
    assert convo == [{"author": "rider", "text": "First question"},
                     {"author": "bot", "text": "Earlier answer"},
                     {"author": "rider", "text": "Follow-up"}]
    assert all("Bronze" not in m["text"] for m in convo)


async def test_bots_and_dms_are_ignored():
    backend = MagicMock()
    backend.ask = AsyncMock()
    bot = _bot(backend)
    await bot.on_message(_message(7, SimpleNamespace(id=1), bot=True))
    dm = _message(7, SimpleNamespace(id=1))
    dm.guild = None
    await bot.on_message(dm)
    backend.ask.assert_not_awaited()


def _interaction(bot, message):
    response = MagicMock()
    response.send_modal = AsyncMock()
    response.defer = AsyncMock()
    response.edit_message = AsyncMock()
    response.is_done = MagicMock(return_value=True)
    return SimpleNamespace(client=bot, user=SimpleNamespace(id=1, display_name="Admin", roles=[SimpleNamespace(id=99)]),
                           message=message, response=response, edit_original_response=AsyncMock(),
                           followup=SimpleNamespace(send=AsyncMock()))


async def test_rejecting_a_draft_needs_no_modal():
    backend = MagicMock()
    backend.decide_reply = AsyncMock(return_value={})
    bot = _bot(backend)
    message = SimpleNamespace(embeds=[embeds.draft_embed({"id": "d1", "draft": "Hi", "question": "Q"})])
    interaction = _interaction(bot, message)
    await admin.ActionButton("draft", "reject", "d1").callback(interaction)
    interaction.response.send_modal.assert_not_awaited()  # a modal without inputs is refused by Discord
    backend.decide_reply.assert_awaited_once_with("d1", "reject", "Admin")


async def test_editing_a_long_draft_starts_from_the_whole_text():
    bot = _bot()
    long_draft = "Lang forklaring. " * 150  # ~2500 characters, more than an embed field holds
    message = SimpleNamespace(embeds=[embeds.draft_embed({"id": "d1", "draft": long_draft, "question": "Q"})])
    interaction = _interaction(bot, message)
    await admin.ActionButton("draft", "edit", "d1").callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert modal.text.default == long_draft.strip()


async def test_editing_a_proposal_after_a_restart_still_knows_the_divisions():
    bot = _bot()  # fresh bot: nothing remembered in memory
    proposal = {"id": "p1", "zwiftId": "1", "name": "Rider", "currentCategory": "Gold",
                "proposedCategory": "Silver", "divisions": ["Gold", "Silver", "Bronze"]}
    interaction = _interaction(bot, SimpleNamespace(embeds=[embeds.proposal_embed(proposal)]))
    await admin.ActionButton("prop", "edit", "p1").callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert modal.divisions == ["Gold", "Silver", "Bronze"]
    assert admin._division("silver", modal.divisions) == "Silver"


async def test_unanswered_questions_are_posted_with_a_solved_button_and_acknowledged():
    backend = MagicMock()
    backend.pending = AsyncMock(return_value=[
        {"kind": "unanswered", "id": "u1", "unanswered": {"id": "u1", "question": "Må jeg køre MTB?",
                                                          "missing": "bike rules", "threadId": "77"}}])
    backend.ack = AsyncMock()
    bot = _bot(backend)
    admin_channel = MagicMock(guild=SimpleNamespace(id=11))
    admin_channel.send = AsyncMock(return_value=SimpleNamespace(id=31))
    bot.get_channel = MagicMock(return_value=admin_channel)
    assert await bot.relay_once() == 1
    embed = admin_channel.send.await_args.kwargs["embed"]
    view = admin_channel.send.await_args.kwargs["view"]
    assert embed.description == "Må jeg køre MTB?"
    fields = {f.name: f.value for f in embed.fields}
    assert fields["Missing"] == "bike rules" and "discord.com/channels/11/77" in fields["Thread"]
    assert [c.custom_id for c in view.children] == ["dcu:unans:resolve:u1"]
    backend.ack.assert_awaited_once_with("unanswered", "u1", 31)


async def test_solved_marks_the_question_resolved():
    backend = MagicMock()
    backend.resolve_unanswered = AsyncMock(return_value={})
    bot = _bot(backend)
    interaction = _interaction(bot, SimpleNamespace(embeds=[embeds.unanswered_embed({"id": "u1", "question": "Q"})]))
    await admin.ActionButton("unans", "resolve", "u1").callback(interaction)
    backend.resolve_unanswered.assert_awaited_once_with("u1", "Admin")
    edited = interaction.edit_original_response.await_args.kwargs
    assert edited["view"] is None and "Solved" in {f.name: f.value for f in edited["embed"].fields}["Decision"]


async def test_a_question_solved_on_the_admin_page_updates_the_discord_post():
    backend = MagicMock()
    backend.pending = AsyncMock(return_value=[
        {"kind": "unanswered_resolved", "id": "u1", "messageId": "31", "resolvedBy": "boss", "note": "fixed"}])
    backend.ack = AsyncMock()
    bot = _bot(backend)
    post = MagicMock(components=[object()], embeds=[embeds.unanswered_embed({"id": "u1", "question": "Q"})])
    post.edit = AsyncMock()
    admin_channel = MagicMock()
    admin_channel.fetch_message = AsyncMock(return_value=post)
    bot.get_channel = MagicMock(return_value=admin_channel)
    assert await bot.relay_once() == 1
    assert post.edit.await_args.kwargs["view"] is None
    backend.ack.assert_awaited_once_with("unanswered_resolved", "u1")


# --- admin chat -------------------------------------------------------------------

ADMIN_ROLE = [SimpleNamespace(id=99)]


def _admin_message(channel, content, author_id=7, roles=ADMIN_ROLE, mentions=(), msg_id=1):
    author = SimpleNamespace(id=author_id, bot=False, display_name="Boss", roles=list(roles))
    return SimpleNamespace(id=msg_id, author=author, channel=channel, content=content, guild=object(),
                           mentions=list(mentions))


def _admin_thread(owner_id, history=()):
    class Thread(discord.Thread):
        def __init__(self):  # skip discord's constructor
            pass

    thread = Thread()
    thread.id, thread.parent_id, thread.owner_id = 950, 2, owner_id

    async def _history(limit, oldest_first):
        for m in reversed(history):  # newest first, like Discord
            yield m

    object.__setattr__(thread, "history", _history)
    object.__setattr__(thread, "send", AsyncMock(return_value=SimpleNamespace(id=77)))
    object.__setattr__(thread, "typing", MagicMock(return_value=FakeTyping()))
    return thread


async def test_an_admin_mentioning_the_bot_gets_a_thread_and_a_move_card():
    backend = MagicMock()
    card = {"id": "p9", "zwiftId": "42", "name": "Rider", "origin": "admin", "requestedBy": "Boss",
            "currentCategory": "Gold", "proposedCategory": "Silver", "divisions": ["Gold", "Silver"]}
    backend.admin_ask = AsyncMock(return_value={"reply": "Forslaget er lagt her.", "proposals": [card]})
    backend.ack = AsyncMock()
    bot = _bot(backend)
    thread = MagicMock(id=950)
    thread.send = AsyncMock(side_effect=[SimpleNamespace(id=1), SimpleNamespace(id=78)])
    thread.typing = MagicMock(return_value=FakeTyping())
    msg = _admin_message(SimpleNamespace(id=2), "<@500> flyt Rider til Silver", mentions=[SimpleNamespace(id=500)])
    msg.create_thread = AsyncMock(return_value=thread)
    await bot.on_message(msg)

    assert msg.create_thread.await_args.kwargs["name"] == "Boss: flyt Rider til Silver"
    backend.admin_ask.assert_awaited_once_with(
        [{"author": "admin", "name": "Boss", "text": "flyt Rider til Silver"}], 950, "Boss")
    assert thread.send.await_args_list[0].args == ("Forslaget er lagt her.",)
    posted = thread.send.await_args_list[1].kwargs
    assert posted["embed"].title == "Move requested by Boss: Rider"
    assert [c.custom_id for c in posted["view"].children][0] == "dcu:prop:approve:p9"
    backend.ack.assert_awaited_once_with("proposal", "p9", 78, channel_id=950)
    assert bot.divisions["p9"] == ["Gold", "Silver"]


async def test_the_admin_channel_ignores_non_admins_and_unmentioned_chatter():
    backend = MagicMock()
    backend.admin_ask = AsyncMock()
    backend.ask = AsyncMock()
    bot = _bot(backend)
    channel = SimpleNamespace(id=2)
    for msg in (_admin_message(channel, "<@500> hi", roles=[], mentions=[SimpleNamespace(id=500)]),
                _admin_message(channel, "just talking among admins")):
        msg.create_thread = AsyncMock()
        await bot.on_message(msg)
        msg.create_thread.assert_not_awaited()
    # A thread an admin opened on a proposal post: only a mention gets an answer.
    await bot.on_message(_admin_message(_admin_thread(owner_id=7), "what about this one?"))
    backend.admin_ask.assert_not_awaited()
    backend.ask.assert_not_awaited()


async def test_follow_ups_in_the_bots_thread_carry_the_conversation():
    backend = MagicMock()
    backend.admin_ask = AsyncMock(return_value={"reply": "Gold, fra vELO.", "proposals": []})
    bot = _bot(backend)
    starter = _admin_message(None, "<@500> hvorfor er Rider i Gold?", mentions=[SimpleNamespace(id=500)])
    history = [_admin_message(None, "Rider er i Gold fordi ...", author_id=500, msg_id=2),
               _admin_message(None, "random member", author_id=8, roles=[], msg_id=3),
               _admin_message(None, "og hvad foreslår du?", msg_id=4)]
    thread = _admin_thread(owner_id=500, history=history)
    bot._starter = AsyncMock(return_value=starter)
    await bot.on_message(_admin_message(thread, "og hvad foreslår du?", msg_id=4))
    convo = backend.admin_ask.await_args.args[0]
    assert convo == [{"author": "admin", "name": "Boss", "text": "hvorfor er Rider i Gold?"},
                     {"author": "bot", "text": "Rider er i Gold fordi ..."},
                     {"author": "admin", "name": "Boss", "text": "og hvad foreslår du?"}]
    thread.send.assert_awaited_once_with("Gold, fra vELO.")


def _history_message(content, author_id, msg_id):
    """A message as read from the thread history: the author is a plain user, without roles."""
    author = SimpleNamespace(id=author_id, bot=False, display_name="Boss")
    return SimpleNamespace(id=msg_id, author=author, channel=None, content=content, guild=object(), mentions=[])


async def test_follow_ups_work_when_the_history_has_users_without_roles():
    backend = MagicMock()
    backend.admin_ask = AsyncMock(return_value={"reply": "2. Division.", "proposals": []})
    bot = _bot(backend)
    starter = _history_message("<@500> hvilken division er Torben i?", 7, 1)
    history = [_history_message("Jeg kan ikke finde Torben.", 500, 2),
               _history_message("prøv Thorsten", 9, 3),       # another admin
               _history_message("hvad med mig?", 8, 4),       # not an admin
               _history_message("Sorry. Thorben Madsen", 7, 5)]
    thread = _admin_thread(owner_id=500, history=history)

    async def fetch_member(user_id):
        return SimpleNamespace(id=user_id, roles=ADMIN_ROLE if user_id == 9 else [])

    thread.guild = SimpleNamespace(fetch_member=AsyncMock(side_effect=fetch_member))
    bot._starter = AsyncMock(return_value=starter)
    await bot.on_message(_admin_message(thread, "Sorry. Thorben Madsen", msg_id=5))
    convo = backend.admin_ask.await_args.args[0]
    assert [(m["author"], m["text"]) for m in convo] == [
        ("admin", "hvilken division er Torben i?"), ("bot", "Jeg kan ikke finde Torben."),
        ("admin", "prøv Thorsten"), ("admin", "Sorry. Thorben Madsen")]
    assert [c.args[0] for c in thread.guild.fetch_member.await_args_list] == [9, 8]  # the asker is known


async def test_a_move_decided_on_the_admin_page_updates_the_thread_post():
    backend = MagicMock()
    backend.pending = AsyncMock(return_value=[{"kind": "proposal_decided", "id": "p9", "messageId": "78",
                                               "channelId": "950", "proposal": {"status": "approved"}}])
    backend.ack = AsyncMock()
    bot = _bot(backend)
    post = MagicMock(components=[object()], embeds=[embeds.proposal_embed({"id": "p9", "origin": "admin"})])
    post.edit = AsyncMock()
    thread = MagicMock(archived=True)
    thread.edit = AsyncMock()
    thread.fetch_message = AsyncMock(return_value=post)
    admin_channel = MagicMock()
    bot.get_channel = MagicMock(side_effect=lambda cid: admin_channel if cid == 2 else thread)
    assert await bot.relay_once() == 1
    thread.fetch_message.assert_awaited_once_with(78)
    admin_channel.fetch_message.assert_not_called()
    assert post.edit.await_args.kwargs["view"] is None


def test_proposal_cards_show_current_velo_and_placement_and_keep_numbered_names_plain():
    p = {"id": "p1", "zwiftId": "1", "name": "Rider", "currentCategory": "6. Division",
         "proposedCategory": "2. Division", "divisions": ["1. Division", "2. Division", "6. Division"],
         "rider": {"velo": 1882, "max30": 1902, "locked": False, "assignedFrom": "admin",
                   "holdCategory": "6. Division", "selfSelected": None}}
    e = embeds.proposal_embed(p)
    lines = e.description.splitlines()
    assert lines[0] == "**6\\. Division → 2\\. Division**"  # not a numbered list in Discord
    assert lines[1] == "vELO 1882 · max30 1902"
    assert lines[2] == "✋ Placed by hand by an admin (6\\. Division)"
    # Edit after a restart still reads the plain division names back from the post.
    assert admin.post_divisions(SimpleNamespace(embeds=[e])) == ["1. Division", "2. Division", "6. Division"]

    assert embeds.placement_text({"locked": True, "assignedFrom": "admin"}).startswith("🔒 Locked after racing")
    assert embeds.placement_text({"assignedFrom": "predicted", "holdCategory": "Gold"}) == \
        "Held from a predicted vELO (Gold)"
    assert embeds.placement_text({"selfSelected": "Gold"}) == "Assigned automatically from vELO · self-selected Gold"
    no_numbers = embeds.proposal_embed({**p, "rider": {"velo": None, "max30": None}})
    assert no_numbers.description.splitlines()[1] == "vELO — · max30 —"


# --- race-day announcement -------------------------------------------------------


def _announcing(decision=None):
    backend = MagicMock()
    backend.ack = AsyncMock()
    backend.decide_announcement = AsyncMock(return_value=decision or {"status": "approved", "finalText": "Løb i dag"})
    backend.claim_announcement = AsyncMock()
    backend.release_announcement = AsyncMock()
    bot = _bot(backend)
    channel = MagicMock()
    channel.send = AsyncMock(return_value=SimpleNamespace(id=71))
    bot.get_channel = MagicMock(return_value=channel)
    post = SimpleNamespace(embeds=[embeds.announcement_embed({"id": "2026-12-16", "draft": "**Løb** i dag"}, 3)])
    return bot, backend, channel, _interaction(bot, post)


def test_announcement_channel_has_a_default():
    env = {"DISCORD_BOT_TOKEN": "t", "HELP_CHANNEL_ID": "1", "ADMIN_CHANNEL_ID": "2", "ADMIN_ROLE_ID": "3",
           "BACKEND_URL": "https://x/", "BOT_SHARED_SECRET": "s"}
    assert load(env).announcement_channel_id == 1568569640916090920
    assert load({**env, "ANNOUNCEMENT_CHANNEL_ID": "4"}).announcement_channel_id == 4


async def test_an_announcement_draft_goes_to_the_admin_channel_only():
    bot, backend, _, _ = _announcing()
    backend.pending = AsyncMock(return_value=[
        {"kind": "announcement_draft", "id": "2026-12-16", "announcement": {"id": "2026-12-16", "draft": "Hej"}}])
    admin_channel = MagicMock()
    admin_channel.send = AsyncMock(return_value=SimpleNamespace(id=12))
    bot.get_channel = MagicMock(side_effect={2: admin_channel}.__getitem__)
    assert await bot.relay_once() == 1
    sent = admin_channel.send.await_args.kwargs
    assert sent["embed"].description == "Hej"
    ids = [c.custom_id for c in sent["view"].children]
    assert ids == [f"dcu:ann:{a}:2026-12-16" for a in ("approve", "adjust", "edit", "reject")]
    assert all(admin.ActionButton.__discord_ui_compiled_template__.match(i) for i in ids)
    backend.ack.assert_awaited_once_with("announcement_draft", "2026-12-16", 12)


async def test_approving_posts_once_even_if_the_ack_fails():
    bot, backend, channel, interaction = _announcing()
    backend.ack = AsyncMock(side_effect=[BackendError("down", 500), None])
    await admin.ActionButton("ann", "approve", "2026-12-16").callback(interaction)
    backend.pending = AsyncMock(return_value=[{"kind": "announcement", "id": "2026-12-16", "text": "Løb i dag"}])
    interaction.followup.send.assert_not_awaited()  # it is posted: the admin isn't told it failed
    assert await bot.relay_once() == 1  # the relay only retries the ack
    assert backend.ack.await_count == 2
    channel.send.assert_awaited_once()
    assert channel.send.await_args.args == ("Løb i dag",)
    mentions = channel.send.await_args.kwargs["allowed_mentions"]
    assert (mentions.everyone, mentions.roles, mentions.users) == (True, False, False)
    assert bot.get_channel.call_args_list[0].args == (bot.config.announcement_channel_id,)


async def test_editing_starts_from_the_draft_and_posts_the_new_text():
    bot, backend, channel, interaction = _announcing({"status": "edited", "finalText": "Ny tekst"})
    await admin.ActionButton("ann", "edit", "2026-12-16").callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert modal.text.default == "**Løb** i dag"
    channel.send.assert_not_awaited()
    modal.text._value = "Ny tekst"
    await modal.on_submit(interaction)
    backend.decide_announcement.assert_awaited_once_with("2026-12-16", "edit", "Admin", text="Ny tekst")
    assert channel.send.await_args.args == ("Ny tekst",)


async def test_adjusting_updates_the_draft_and_posts_nothing():
    bot, backend, channel, interaction = _announcing()
    backend.adjust_announcement = AsyncMock(return_value={"id": "2026-12-16", "title": "Stage 7", "draft": "Kort"})
    await admin.ActionButton("ann", "adjust", "2026-12-16").callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    modal.instruction._value = "Kortere"
    await modal.on_submit(interaction)
    backend.adjust_announcement.assert_awaited_once_with("2026-12-16", "Kortere", "Admin", "**Løb** i dag")
    shown = interaction.edit_original_response.await_args.kwargs
    assert shown["embed"].description == "Kort" and len(shown["view"].children) == 4  # still undecided
    channel.send.assert_not_awaited()
    backend.decide_announcement.assert_not_awaited()


@pytest.mark.parametrize("error", [BackendError("It is unchanged", 502), asyncio.TimeoutError()])
async def test_a_failed_adjustment_leaves_the_post_alone(error):
    bot, backend, _, interaction = _announcing()
    backend.adjust_announcement = AsyncMock(side_effect=error)
    modal = admin.AnnouncementAdjustModal(bot, "2026-12-16", "Hej")
    modal.instruction._value = "Kortere"
    await modal.on_submit(interaction)
    interaction.edit_original_response.assert_not_awaited()
    assert "unchanged" in interaction.followup.send.await_args.args[0]


async def test_approve_sends_the_text_on_the_screen():
    bot, backend, _, interaction = _announcing()
    await admin.ActionButton("ann", "approve", "2026-12-16").callback(interaction)
    backend.decide_announcement.assert_awaited_once_with("2026-12-16", "approve", "Admin", text="**Løb** i dag")


async def test_rejecting_posts_nothing_and_non_admins_cannot_decide():
    bot, backend, channel, interaction = _announcing({"status": "rejected"})
    interaction.user.roles = []
    await admin.ActionButton("ann", "approve", "2026-12-16").callback(interaction)
    backend.decide_announcement.assert_not_awaited()
    interaction.user.roles = [SimpleNamespace(id=99)]
    await admin.ActionButton("ann", "reject", "2026-12-16").callback(interaction)
    backend.decide_announcement.assert_awaited_once()
    channel.send.assert_not_awaited()


async def test_the_admin_is_told_when_the_channel_refuses_the_post():
    bot, _, channel, interaction = _announcing()
    channel.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "Missing Permissions"))
    await admin.ActionButton("ann", "approve", "2026-12-16").callback(interaction)
    assert "failed" in interaction.followup.send.await_args.args[0]
    bot.backend.release_announcement.assert_awaited_once_with("2026-12-16")  # may be tried again


async def test_a_restarted_bot_never_repeats_a_post_whose_ack_was_lost():
    bot, backend, channel, interaction = _announcing()
    backend.ack = AsyncMock(side_effect=BackendError("down", 500))
    await admin.ActionButton("ann", "approve", "2026-12-16").callback(interaction)
    channel.send.assert_awaited_once()

    restarted = _bot(backend)  # nothing remembered in memory
    backend.ack = AsyncMock()
    backend.pending = AsyncMock(return_value=[
        {"kind": "announcement", "id": "2026-12-16", "text": "Løb i dag", "claimed": True}])
    admin_channel = MagicMock()
    admin_channel.send = AsyncMock()
    restarted.get_channel = MagicMock(side_effect=lambda cid: admin_channel if cid == 2 else channel)
    assert await restarted.relay_once() == 1
    channel.send.assert_awaited_once()  # still only the first post
    assert "check the channel" in admin_channel.send.await_args.args[0]
    backend.ack.assert_awaited_once_with("announcement_unconfirmed", "2026-12-16")


async def test_nothing_is_sent_without_the_claim():
    bot, backend, channel, interaction = _announcing()
    backend.claim_announcement = AsyncMock(side_effect=BackendError("taken", 409))
    await admin.ActionButton("ann", "approve", "2026-12-16").callback(interaction)
    channel.send.assert_not_awaited()


async def test_an_unclear_discord_error_keeps_the_claim():
    bot, backend, channel, interaction = _announcing()
    channel.send = AsyncMock(side_effect=asyncio.TimeoutError())
    await admin.ActionButton("ann", "approve", "2026-12-16").callback(interaction)
    backend.release_announcement.assert_not_awaited()
    assert "won't send it again" in interaction.followup.send.await_args.args[0]
