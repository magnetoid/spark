"""Phase 4: reply early. A comment under a post that went out in the last 24 hours comes first in
the open inbox, the first comment on such a post asks for a reply once, and the reply score says how
many of the comments from a post's first day were answered within two hours."""

from datetime import UTC, datetime, timedelta

import httpx
import respx
from sqlalchemy import select

from spark.config import get_settings
from spark.models import InboxItem, OutboundEvent, Post, PostStatus, PostTarget
from spark.services import dashboard, outbox, reply_early
from tests.api.conftest import API
from tests.api.test_phase9 import Z, _comment_event, _signed, zacc  # noqa: F401

NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


async def _item(db, acc, ext, *, received, post_at=None, kind="comment", thread="p1", **kw):
    it = InboxItem(
        brand_id=acc.brand_id,
        account_id=acc.id,
        kind=kind,
        external_id=ext,
        thread_id=thread,
        direction=kw.pop("direction", "incoming"),
        author_name=kw.pop("author", "Dana"),
        text=kw.pop("text", "Nice"),
        received_at=received,
        post_at=post_at,
        status=kw.pop("status", "open"),
        **kw,
    )
    db.add(it)
    await db.commit()
    return it


async def _published(db, acc, remote_id, at) -> PostTarget:
    p = Post(brand_id=acc.brand_id, content="Autumn workshops", status=PostStatus.published)
    t = PostTarget(
        account_id=acc.id, status=PostStatus.published, published_at=at, remote_id=remote_id
    )
    p.targets = [t]
    db.add(p)
    await db.commit()
    return t


def _webhook_comment(eid, cid, at, *, post="p1", own=False, parent=None, text="How much?"):
    ev = _comment_event(eid=eid, cid=cid, text=text)
    ev["comment"]["createdAt"] = _iso(at)
    ev["comment"]["postId"] = post
    ev["comment"]["parentCommentId"] = parent
    ev["comment"]["author"]["isOwnAccount"] = own
    ev["post"]["id"] = post
    return ev


async def _send(anon, ev):
    raw, headers = _signed(ev)
    r = await anon.post("/webhooks/zernio", content=raw, headers=headers)
    assert r.status_code == 200, r.text


async def _one(db, ext) -> InboxItem:
    return await db.scalar(
        select(InboxItem)
        .where(InboxItem.external_id == ext)
        .execution_options(populate_existing=True)
    )


# ---- when the post went out -------------------------------------------------------------------
async def test_a_comment_takes_the_time_of_sparks_own_post(anon, db, zacc):  # noqa: F811
    now = datetime.now(UTC).replace(microsecond=0)
    await _published(db, zacc, "p1", now - timedelta(hours=1))
    await _send(anon, _webhook_comment("ev1", "c1", now - timedelta(minutes=5)))
    it = await _one(db, "c1")
    assert it.post_at is not None
    assert it.post_at.replace(tzinfo=UTC) == now - timedelta(hours=1)


async def test_a_comment_on_an_unknown_post_has_no_post_time(anon, db, zacc):  # noqa: F811
    await _send(anon, _webhook_comment("ev1", "c1", datetime.now(UTC), post="elsewhere"))
    assert (await _one(db, "c1")).post_at is None


@respx.mock
async def test_sync_keeps_the_time_the_network_gives_for_the_post(api, db, brand, zacc):  # noqa: F811
    respx.get(f"{Z}/inbox/comments").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "p9",
                        "accountId": "z-ig",
                        "content": "Post nine",
                        "createdTime": "2026-11-06T10:00:00Z",
                    }
                ],
                "pagination": {"hasMore": False},
            },
        )
    )
    respx.get(f"{Z}/inbox/comments/p9").mock(
        return_value=httpx.Response(
            200,
            json={
                "comments": [
                    {
                        "id": "c9",
                        "message": "love this",
                        "createdTime": "2026-11-06T11:00:00Z",
                        "from": {"id": "u9", "name": "Lee", "isOwner": False},
                    }
                ]
            },
        )
    )
    empty = httpx.Response(200, json={"data": [], "pagination": {"hasMore": False}})
    for path in ("conversations", "reviews", "mentions"):
        respx.get(f"{Z}/inbox/{path}").mock(return_value=empty)
    # an item that came in before Spark kept the post's time gets it on the next sync
    old = await _item(db, zacc, "c9", received=datetime(2026, 11, 6, 11, tzinfo=UTC), thread="p9")
    assert old.post_at is None
    r = await api.post(f"{API}/brands/{brand.id}/inbox/sync")
    assert r.status_code == 200, r.text
    it = await _one(db, "c9")
    assert it.post_at.replace(tzinfo=UTC) == datetime(2026, 11, 6, 10, tzinfo=UTC)


# ---- the open inbox: fresh posts first ----------------------------------------------------------
async def test_open_inbox_lists_comments_on_fresh_posts_first(api, db, brand, zacc):  # noqa: F811
    now = datetime.now(UTC)
    await _item(
        db,
        zacc,
        "old",
        received=now - timedelta(minutes=5),
        post_at=now - timedelta(days=3),
        thread="p-old",
    )
    await _item(
        db, zacc, "fresh", received=now - timedelta(hours=3), post_at=now - timedelta(hours=5)
    )
    await _item(db, zacc, "dm", kind="message", received=now - timedelta(minutes=1), thread="conv")
    await _item(
        db,
        zacc,
        "done",
        received=now - timedelta(minutes=2),
        post_at=now - timedelta(hours=5),
        status="resolved",
    )
    out = (await api.get(f"{API}/brands/{brand.id}/inbox")).json()
    assert [i["external_id"] for i in out["items"]] == ["fresh", "dm", "old"]
    assert [i["fresh"] for i in out["items"]] == [True, False, False]
    assert out["items"][0]["post_at"] is not None
    assert out["counts"]["fresh"] == 1

    only = (await api.get(f"{API}/brands/{brand.id}/inbox", params={"fresh": "true"})).json()
    assert [i["external_id"] for i in only["items"]] == ["fresh"]

    # the other views stay in time order
    everything = (await api.get(f"{API}/brands/{brand.id}/inbox", params={"status": "all"})).json()
    assert [i["external_id"] for i in everything["items"]] == ["dm", "done", "old", "fresh"]


async def test_today_counts_comments_waiting_on_fresh_posts(db, brand, zacc):  # noqa: F811
    await _item(db, zacc, "a", received=NOW - timedelta(hours=1), post_at=NOW - timedelta(hours=2))
    await _item(db, zacc, "b", received=NOW - timedelta(hours=1), post_at=NOW - timedelta(days=2))
    await _item(db, zacc, "c", received=NOW, post_at=NOW - timedelta(hours=2), status="resolved")
    out = await dashboard.today(db, brand, now=NOW)
    assert out["needs_you"]["reply_now"] == 1 and out["needs_you"]["replies"] == 2


# ---- a reply made on the network itself ---------------------------------------------------------
async def test_a_reply_made_on_the_network_counts_as_answered(anon, db, zacc):  # noqa: F811
    at = datetime(2026, 11, 7, 10, tzinfo=UTC)
    await _send(anon, _webhook_comment("ev1", "c1", at))
    await _send(
        anon,
        _webhook_comment(
            "ev2", "c2", at + timedelta(minutes=20), own=True, parent="c1", text="120"
        ),
    )
    it = await _one(db, "c1")
    assert it.status == "resolved"
    assert it.replied_at.replace(tzinfo=UTC) == at + timedelta(minutes=20)


async def test_a_later_reply_does_not_move_the_first_answer(anon, db, zacc):  # noqa: F811
    at = datetime(2026, 11, 7, 10, tzinfo=UTC)
    await _send(anon, _webhook_comment("ev1", "c1", at))
    for n, minutes in enumerate((20, 90)):
        await _send(
            anon,
            _webhook_comment(
                f"r{n}", f"own{n}", at + timedelta(minutes=minutes), own=True, parent="c1"
            ),
        )
    assert (await _one(db, "c1")).replied_at.replace(tzinfo=UTC) == at + timedelta(minutes=20)


# ---- the reply score ------------------------------------------------------------------------------
async def _early(db, acc, ext, minutes_to_reply=None, **kw):
    """A comment that came in an hour after its post went out, two days ago."""
    posted = NOW - timedelta(days=2)
    received = kw.pop("received", posted + timedelta(hours=1))
    replied = received + timedelta(minutes=minutes_to_reply) if minutes_to_reply else None
    return await _item(
        db,
        acc,
        ext,
        received=received,
        post_at=kw.pop("post_at", posted),
        replied_at=replied,
        status=kw.pop("status", "resolved" if replied else "open"),
        **kw,
    )


async def test_reply_score_is_the_share_of_early_comments_answered_in_two_hours(db, brand, zacc):  # noqa: F811
    for n, minutes in enumerate((10, 30, 119)):
        await _early(db, zacc, f"fast{n}", minutes)
    await _early(db, zacc, "slow", 300)
    await _early(db, zacc, "open1")
    await _early(db, zacc, "open2")
    # none of these count
    await _early(db, zacc, "late", 5, received=NOW - timedelta(hours=10))  # two days after the post
    await _early(db, zacc, "spam", intent="spam")
    await _early(db, zacc, "archived", status="archived")
    await _early(db, zacc, "ours", direction="outgoing")
    await _early(db, zacc, "dm", 5, kind="message")
    await _early(db, zacc, "unknown", 5, post_at=None)
    await _early(  # no answer yet, but still inside its two hours
        db, zacc, "in-time", received=NOW - timedelta(minutes=30), post_at=NOW - timedelta(hours=1)
    )
    await _early(
        db, zacc, "ancient", 5, received=NOW - timedelta(days=40), post_at=NOW - timedelta(days=40)
    )
    out = await reply_early.score(db, brand, now=NOW)
    assert out["comments"] == 6 and out["within_2h"] == 3 and out["answered"] == 4
    assert out["score"] == 50 and out["status"] == "ready"
    assert out["median_minutes"] == 74  # of 10, 30, 119 and 300: between 30 and 119, rounded
    assert out["unknown"] == 1  # comments whose post time Spark does not know
    assert out["days"] == 30 and out["min_comments"] == 5
    assert out["fast_hours"] == 2 and out["fresh_hours"] == 24


async def test_reply_score_waits_for_five_comments(db, brand, zacc):  # noqa: F811
    for n in range(4):
        await _early(db, zacc, f"c{n}", 10)
    out = await reply_early.score(db, brand, now=NOW)
    assert out["score"] is None and out["status"] == "learning" and out["comments"] == 4


async def test_reply_score_route(api, anon, db, brand, zacc):  # noqa: F811
    now = datetime.now(UTC)
    for n in range(5):
        await _item(
            db,
            zacc,
            f"c{n}",
            received=now - timedelta(hours=20),
            post_at=now - timedelta(hours=21),
            replied_at=now - timedelta(hours=19, minutes=30),
            status="resolved",
        )
    r = await api.get(f"{API}/brands/{brand.id}/inbox/reply-score")
    assert r.status_code == 200, r.text
    assert r.json()["score"] == 100 and r.json()["median_minutes"] == 30
    assert (await anon.get(f"{API}/brands/{brand.id}/inbox/reply-score")).status_code == 401


# ---- the reminder: the first comment on a fresh post ----------------------------------------------
async def _reminders(db) -> list[OutboundEvent]:
    q = select(OutboundEvent).where(OutboundEvent.event == "inbox.reply_now")
    return list((await db.execute(q.order_by(OutboundEvent.id))).scalars())


async def test_the_first_comment_on_a_fresh_post_asks_for_a_reply_once(anon, db, zacc):  # noqa: F811
    now = datetime.now(UTC).replace(microsecond=0)
    await _published(db, zacc, "p1", now - timedelta(minutes=40))
    await _send(anon, _webhook_comment("ev1", "c1", now - timedelta(minutes=1)))
    await _send(anon, _webhook_comment("ev2", "c2", now, text="Me too"))
    events = await _reminders(db)
    assert len(events) == 1
    data = events[0].data
    assert data["item"]["text"] == "How much?" and data["item"]["handle"] == "acme.ig"
    assert data["post"]["minutes_old"] == 39 and data["post"]["content"] == "Autumn workshops"


async def test_no_reminder_for_an_old_post_or_our_own_comment(anon, db, zacc):  # noqa: F811
    now = datetime.now(UTC).replace(microsecond=0)
    await _published(db, zacc, "p-old", now - timedelta(days=3))
    await _published(db, zacc, "p-new", now - timedelta(hours=1))
    await _send(anon, _webhook_comment("ev1", "c1", now, post="p-old"))
    await _send(anon, _webhook_comment("ev2", "c2", now, post="p-new", own=True))
    assert await _reminders(db) == []
    # our own first comment does not use up the reminder
    await _send(anon, _webhook_comment("ev3", "c3", now, post="p-new"))
    assert len(await _reminders(db)) == 1


def test_the_reminder_goes_to_chat_with_its_own_switch():
    assert outbox.CHAT_SWITCH["inbox.reply_now"] == "chat_on_reply_now"
    assert get_settings().chat_on_reply_now is True
    assert "inbox.reply_now" in outbox.EVENTS
    data = {
        "item": {
            "author": "Dana",
            "handle": "acme.ig",
            "platform": "instagram",
            "text": "How much?",
        },
        "post": {"minutes_old": 39, "content": "Autumn workshops"},
    }
    text, link, label = outbox.describe("inbox.reply_now", data, "Acme")
    assert text.startswith("[Acme] The first comment is in on the post from 39 minutes ago")
    assert "acme.ig (instagram)" in text and "Dana: “How much?”" in text
    assert link.endswith("/inbox?fresh=1") and label == "Reply in Spark"
    hours = {**data, "post": {"minutes_old": 185}}
    assert "from 3 hours ago" in outbox.describe("inbox.reply_now", hours, "")[0]
