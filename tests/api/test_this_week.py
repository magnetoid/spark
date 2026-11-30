"""Phase 4: three things to do this week, in the Monday digest. Picked in order of what matters
most: channels Spark can't publish to, weekly goals short of posts, channels with nothing
planned, a standout post nobody made more of, slow replies to comments on new posts, and the
best time to post. One pick per kind, at most three."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from spark.models import Metric, Post, PostStatus, PostTarget, SocialAccount
from spark.services import notify, this_week
from spark.services.email import ConsoleSender

MON = datetime(2026, 11, 23, 7, tzinfo=UTC)  # the digest goes out Mondays 07:00 UTC


async def _acc(db, brand, **kw) -> SocialAccount:
    acc = await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))
    for k, v in kw.items():
        setattr(acc, k, v)
    await db.commit()
    return acc


async def _other(db, brand, handle="acme.two", **kw) -> SocialAccount:
    a = SocialAccount(
        brand_id=brand.id, platform="dry_run", external_id=f"x-{handle}", handle=handle, **kw
    )
    a.access_token = "tok"
    db.add(a)
    await db.commit()
    return a


async def _planned(db, acc, when: datetime) -> None:
    p = Post(brand_id=acc.brand_id, content="Soon", status=PostStatus.scheduled, scheduled_at=when)
    p.targets = [PostTarget(account_id=acc.id, status=PostStatus.scheduled, scheduled_at=when)]
    db.add(p)
    await db.commit()


async def _published(db, acc, at: datetime, likes: int, text: str):
    p = Post(brand_id=acc.brand_id, content=text, status=PostStatus.published)
    t = PostTarget(account_id=acc.id, status=PostStatus.published, published_at=at)
    p.targets = [t]
    db.add(p)
    await db.flush()
    db.add(
        Metric(target_id=t.id, captured_at=at + timedelta(days=1), impressions=1000, likes=likes)
    )
    await db.commit()
    return p


def _kinds(picks):
    return [p["kind"] for p in picks]


# ---- the picks -------------------------------------------------------------------------------------
async def test_a_channel_to_reconnect_comes_first(db, brand):
    acc = await _acc(db, brand, extra={"needs_reconnection": True})
    picks = await this_week.picks(db, brand, now=MON)
    assert picks[0] == {
        "kind": "reconnect",
        "text": "Reconnect acme",
        "why": "Spark can't publish to it until you do.",
        "link": "/channels",
    }
    # a channel that can't publish is not also asked for posts
    assert all(acc.handle not in p["text"] for p in picks[1:])

    await _other(db, brand, extra={"needs_reconnection": True})
    picks = await this_week.picks(db, brand, now=MON)
    assert picks[0]["text"] == "Reconnect 2 channels: acme, acme.two"
    assert picks[0]["why"] == "Spark can't publish to them until you do."


async def test_a_weekly_goal_short_of_posts(db, brand):
    acc = await _acc(db, brand, posting_goal=3, posting_goal_since=MON - timedelta(days=30))
    await _planned(db, acc, MON + timedelta(days=2))
    picks = await this_week.picks(db, brand, now=MON)
    assert picks[0] == {
        "kind": "goal",
        "text": "Schedule 2 more posts for acme",
        "why": "Its goal is 3 posts a week and 1 is planned so far.",
        "link": "/publishing",
    }

    two = await _other(db, brand, posting_goal=2, posting_goal_since=MON - timedelta(days=30))
    picks = await this_week.picks(db, brand, now=MON)
    assert picks[0]["text"] == "Schedule 4 more posts across 2 channels"
    assert picks[0]["why"] == "acme needs 2 and acme.two needs 2 to meet their weekly goals."

    for k in range(2):
        await _planned(db, two, MON + timedelta(days=3, hours=k))
    await _planned(db, acc, MON + timedelta(days=4))
    await _planned(db, acc, MON + timedelta(days=5))
    assert "goal" not in _kinds(await this_week.picks(db, brand, now=MON))


async def test_channels_with_nothing_planned(db, brand):
    acc = await _acc(db, brand)
    picks = await this_week.picks(db, brand, now=MON)
    assert picks == [
        {
            "kind": "empty",
            "text": "Plan a post for acme",
            "why": "Nothing is planned for it this week, and posting every week is what grows "
            "accounts most.",
            "link": "/publishing",
        }
    ]
    await _other(db, brand)
    picks = await this_week.picks(db, brand, now=MON)
    assert picks[0]["text"] == "Plan posts for 2 channels: acme, acme.two"

    await _planned(db, acc, MON + timedelta(days=1))
    picks = await this_week.picks(db, brand, now=MON)
    assert picks[0]["text"] == "Plan a post for acme.two"


async def test_the_week_is_the_brands_own(db, brand):
    """Monday 07:00 UTC is still Sunday evening in Los Angeles: the week ahead is next week."""
    brand.timezone = "America/Los_Angeles"
    await db.commit()
    acc = await _acc(db, brand, posting_goal=2, posting_goal_since=MON - timedelta(days=30))
    await _planned(db, acc, MON + timedelta(days=1))  # Tuesday in LA
    picks = await this_week.picks(db, brand, now=MON)
    assert picks[0]["text"] == "Schedule 1 more post for acme"


async def test_a_standout_post_nobody_made_more_of(db, brand):
    acc = await _acc(db, brand)
    await _other(db, brand)
    for i in range(12):
        await _published(db, acc, MON - timedelta(days=35 + i * 4), 10, f"Usual {i}")
    await _published(db, acc, MON - timedelta(days=3), 60, "Our wood oven turns 25")
    for a in (acc, await _other(db, brand, handle="acme.three")):
        await _planned(db, a, MON + timedelta(days=1))
    two = await db.scalar(select(SocialAccount).where(SocialAccount.handle == "acme.two"))
    await _planned(db, two, MON + timedelta(days=1))

    picks = await this_week.picks(db, brand, now=MON)
    assert picks == [
        {
            "kind": "winner",
            "text": "Make more of your standout post",
            "why": '"Our wood oven turns 25" on acme did 6× its usual. Give it a new angle, or '
            "share it to the 2 channels that missed it.",
            "link": "/analytics",
        }
    ]


async def test_slow_replies_and_the_best_time(db, brand, monkeypatch):
    acc = await _acc(db, brand)
    await _planned(db, acc, MON + timedelta(days=1))

    async def score(db, brand, now=None):
        return {"status": "ready", "score": 30, "comments": 12, "days": 30}

    async def best(db, brand, now=None):
        slot = {"weekday": 1, "hour": 9, "posts": 6, "vs_usual": 1.5}
        return {
            "channels": [
                {"handle": "acme", "clear": True, "slots": [slot]},
                {"handle": "acme.old", "clear": False, "slots": []},
            ]
        }

    monkeypatch.setattr(this_week.reply_early, "score", score)
    monkeypatch.setattr(this_week.best_times, "find", best)
    picks = await this_week.picks(db, brand, now=MON)
    assert picks == [
        {
            "kind": "replies",
            "text": "Answer comments on new posts within two hours",
            "why": "In the last 30 days you answered 30% of them that fast.",
            "link": "/inbox?fresh=1",
        },
        {
            "kind": "best_time",
            "text": "Post on acme on Tuesday at 09:00",
            "why": "Its posts then did +50% against its usual, over 6 posts.",
            "link": "/analytics",
        },
    ]


async def test_at_most_three_in_order(db, brand, monkeypatch):
    await _acc(db, brand, extra={"needs_reconnection": True})
    await _other(db, brand, posting_goal=2, posting_goal_since=MON - timedelta(days=30))
    await _other(db, brand, handle="acme.three")

    async def score(db, brand, now=None):
        return {"status": "ready", "score": 10, "comments": 12, "days": 30}

    monkeypatch.setattr(this_week.reply_early, "score", score)
    picks = await this_week.picks(db, brand, now=MON)
    assert _kinds(picks) == ["reconnect", "goal", "empty"]


# ---- the digest ------------------------------------------------------------------------------------
async def test_the_digest_lists_them(db, brand):
    ConsoleSender.sent.clear()
    assert await notify.weekly_digest(db, ConsoleSender()) == 1
    html = ConsoleSender.sent[-1]["html"]
    assert "To do this week" in html and "Plan a post for acme" in html
    assert "posting every week is what grows accounts most" in html
    assert 'href="http://testserver/publishing"' in html


async def test_no_section_when_there_is_nothing_to_do(db, brand):
    acc = await _acc(db, brand)
    await _planned(db, acc, datetime.now(UTC) + timedelta(days=1))
    ConsoleSender.sent.clear()
    await notify.weekly_digest(db, ConsoleSender())
    assert "To do this week" not in ConsoleSender.sent[-1]["html"]
