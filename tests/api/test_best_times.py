"""Phase 4: best times, done honestly. Each channel is compared with its own usual (the median
engagement rate of its posts in the last 90 days); a weekday and hour is rated only once five
posts went out then, and a channel without two such times falls back to the whole brand."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from spark.models import Metric, Post, PostStatus, PostTarget, SocialAccount
from spark.services import best_times
from tests.api.conftest import API
from tests.test_core import _new_token, _tool, mcp  # noqa: F401

# Monday 2026-11-23; the weeks before it carry the posts
MONDAY = datetime(2026, 11, 23, tzinfo=UTC)
NOW = MONDAY + timedelta(days=3, hours=12)


async def _acc(db, brand) -> SocialAccount:
    return await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))


async def _other(db, brand, handle="acme.two", platform="dry_run", active=True) -> SocialAccount:
    a = SocialAccount(
        brand_id=brand.id,
        platform=platform,
        external_id=f"x-{handle}",
        handle=handle,
        is_active=active,
    )
    a.access_token = "tok"
    db.add(a)
    await db.commit()
    return a


async def _posts(db, acc, weekday, hour, likes, n, *, seen=1000, weeks_back=1, minute=0):
    """`n` posts on `weekday` at `hour` UTC, one a week going back from `weeks_back`."""
    for k in range(n):
        at = MONDAY - timedelta(weeks=weeks_back + k) + timedelta(days=weekday, hours=hour)
        at += timedelta(minutes=minute)
        p = Post(
            brand_id=acc.brand_id, content=f"{weekday}-{hour}-{k}", status=PostStatus.published
        )
        t = PostTarget(account_id=acc.id, status=PostStatus.published, published_at=at)
        p.targets = [t]
        db.add(p)
        await db.flush()
        db.add(
            Metric(
                target_id=t.id,
                captured_at=at + timedelta(days=1),
                impressions=seen,
                likes=likes,
            )
        )
    await db.commit()


async def test_a_channels_times_against_its_own_usual(db, brand):
    acc = await _acc(db, brand)
    await _posts(db, acc, 0, 9, likes=30, n=6)  # Monday 09:00, 3%
    await _posts(db, acc, 2, 18, likes=10, n=6)  # Wednesday 18:00, 1%
    out = await best_times.find(db, brand, now=NOW)
    assert out["days"] == 90 and out["min_posts"] == 5 and out["timezone"] == "UTC"
    ch = out["channels"][0]
    assert ch["account_id"] == acc.id and ch["handle"] == "acme" and ch["posts"] == 12
    assert ch["status"] == "ready" and ch["usual_rate_pct"] == 2.0 and ch["clear"] is True
    assert ch["slots_rated"] == 2
    assert ch["slots"] == [
        {"weekday": 0, "hour": 9, "posts": 6, "vs_usual": 1.5, "engagement_rate_pct": 3.0},
        {"weekday": 2, "hour": 18, "posts": 6, "vs_usual": 0.5, "engagement_rate_pct": 1.0},
    ]


async def test_only_what_counts_is_counted(db, brand):
    acc = await _acc(db, brand)
    brand.timezone = "America/Sao_Paulo"  # UTC-3 all year, so the weeks line up
    await db.commit()
    await _posts(db, acc, 0, 12, likes=30, n=5)  # 09:00 in São Paulo
    await _posts(db, acc, 2, 21, likes=10, n=5)  # 18:00 in São Paulo
    await _posts(db, acc, 4, 14, likes=90, n=4)  # four is not enough to rate Friday 11:00
    await _posts(db, acc, 0, 12, likes=0, n=3, seen=10)  # seen by too few to say anything
    await _posts(db, acc, 0, 12, likes=0, n=3, weeks_back=14)  # older than 90 days
    await _posts(db, acc, 0, 12, likes=30, n=1, minute=50)  # 09:50 is still the 09:00 hour
    out = await best_times.find(db, brand, now=NOW)
    ch = out["channels"][0]
    assert out["timezone"] == "America/Sao_Paulo"
    assert ch["posts"] == 15 and ch["slots_rated"] == 2
    assert [(s["weekday"], s["hour"], s["posts"]) for s in ch["slots"]] == [(0, 9, 6), (2, 18, 5)]


async def test_no_time_stands_out_when_the_times_do_about_the_same(db, brand):
    acc = await _acc(db, brand)
    await _posts(db, acc, 0, 9, likes=21, n=5)
    await _posts(db, acc, 2, 18, likes=20, n=5)
    ch = (await best_times.find(db, brand, now=NOW))["channels"][0]
    assert ch["status"] == "ready" and ch["clear"] is False  # 2.1% against 2.0%: within a tenth


async def test_a_channel_without_two_rated_times_falls_back_to_the_brand(db, brand):
    a = await _acc(db, brand)
    b = await _other(db, brand)
    # neither channel has five posts at one time; together they have six at each
    await _posts(db, a, 0, 9, likes=30, n=3)  # 3% against a's usual of 2%
    await _posts(db, a, 3, 15, likes=10, n=3)
    await _posts(db, b, 0, 9, likes=60, n=3)  # 6% against b's usual of 4%
    await _posts(db, b, 3, 15, likes=20, n=3)
    await _other(db, brand, handle="acme.off", active=False)
    out = await best_times.find(db, brand, now=NOW)
    assert [c["handle"] for c in out["channels"]] == ["acme", "acme.two"]
    assert all(c["status"] == "learning" and c["slots"] == [] for c in out["channels"])
    whole = out["brand"]
    assert whole["status"] == "ready" and whole["posts"] == 12 and whole["clear"] is True
    assert whole["slots"] == [
        {"weekday": 0, "hour": 9, "posts": 6, "vs_usual": 1.5, "engagement_rate_pct": None},
        {"weekday": 3, "hour": 15, "posts": 6, "vs_usual": 0.5, "engagement_rate_pct": None},
    ]


async def test_nothing_to_go_on(db, brand):
    out = await best_times.find(db, brand, now=NOW)
    assert out["brand"]["status"] == "learning" and out["brand"]["slots"] == []
    ch = out["channels"][0]
    assert ch["status"] == "learning" and ch["posts"] == 0 and ch["usual_rate_pct"] is None


async def test_at_most_three_times_per_channel_and_five_for_the_brand(db, brand):
    acc = await _acc(db, brand)
    for i, hour in enumerate((7, 9, 11, 13, 15, 17)):
        await _posts(db, acc, 1, hour, likes=10 + i, n=5)
    out = await best_times.find(db, brand, now=NOW)
    ch = out["channels"][0]
    assert ch["slots_rated"] == 6 and [s["hour"] for s in ch["slots"]] == [17, 15, 13]
    assert [s["hour"] for s in out["brand"]["slots"]] == [17, 15, 13, 11, 9]


# ---- where it shows -----------------------------------------------------------------------------
async def test_route(api, anon, db, brand):
    acc = await _acc(db, brand)
    now = datetime.now(UTC)
    for k in range(5):
        for hour, likes in ((9, 30), (18, 10)):
            at = (now - timedelta(weeks=k + 1)).replace(
                hour=hour, minute=0, second=0, microsecond=0
            )
            p = Post(brand_id=brand.id, content="x", status=PostStatus.published)
            t = PostTarget(account_id=acc.id, status=PostStatus.published, published_at=at)
            p.targets = [t]
            db.add(p)
            await db.flush()
            db.add(Metric(target_id=t.id, captured_at=at, impressions=1000, likes=likes))
    await db.commit()
    r = await api.get(f"{API}/brands/{brand.id}/best-times")
    assert r.status_code == 200, r.text
    ch = r.json()["channels"][0]
    assert (
        ch["status"] == "ready"
        and ch["slots"][0]["hour"] == 9
        and ch["slots"][0]["vs_usual"] == 1.5
    )
    assert (await anon.get(f"{API}/brands/{brand.id}/best-times")).status_code == 401
    # Analytics keeps its list, from the same numbers
    best = (await api.get(f"{API}/brands/{brand.id}/analytics")).json()["best_times"]
    assert (
        best[0]["hour"] == 9
        and best[0]["day"] == best_times.DAYS[best[0]["weekday"]]
        and best[0]["vs_usual"] == 1.5
    )


async def test_the_assistant_tool_reads_the_same_numbers(mcp, db, brand):  # noqa: F811
    acc = await _acc(db, brand)
    now = datetime.now(UTC)
    for k in range(5):
        for hour, likes in ((9, 30), (18, 10)):
            at = (now - timedelta(weeks=k + 1)).replace(
                hour=hour, minute=0, second=0, microsecond=0
            )
            p = Post(brand_id=brand.id, content="x", status=PostStatus.published)
            t = PostTarget(account_id=acc.id, status=PostStatus.published, published_at=at)
            p.targets = [t]
            db.add(p)
            await db.flush()
            db.add(Metric(target_id=t.id, captured_at=at, impressions=1000, likes=likes))
    await db.commit()
    token = await _new_token(mcp)
    err, data = await _tool(mcp, token, "best_posting_times")
    assert not err, data
    ch = data["channels"][0]
    assert ch["channel"] == "acme" and ch["status"] == "ready"
    assert ch["best"][0]["hour"] == "09:00" and ch["best"][0]["vs_usual"] == "+50%"
    assert ch["best"][0]["posts"] == 5
    assert "own usual" in data["how"] and data["brand"]["status"] == "ready"
