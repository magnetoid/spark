"""Reply early.

A reply in a post's first hours does the most for it, so three things lean on when the post under
a comment went out (`InboxItem.post_at`):

- the open inbox puts comments on posts from the last 24 hours first;
- the first comment on such a post asks for a reply once (`inbox.reply_now`, see `inbox.upsert`);
- the reply score: of the comments that came in during a post's first 24 hours, the share answered
  within two hours, over the last 30 days. Spam, archived comments, comments whose post time is
  not known and unanswered ones that are still inside their two hours are left out, and there is
  no score below five comments.
"""

from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.models import Brand, InboxItem, PostTarget, SocialAccount
from spark.services.publisher import as_utc

FRESH = timedelta(hours=24)  # a post this young is "fresh"
FAST = timedelta(hours=2)  # a reply this quick counts for the score
SCORE_DAYS = 30
MIN_COMMENTS = 5


async def post_time(db: AsyncSession, account: SocialAccount, thread_id: str | None):
    """When Spark published the post a comment sits under, if Spark published it."""
    if not thread_id:
        return None
    return await db.scalar(
        select(PostTarget.published_at)
        .where(
            PostTarget.account_id == account.id,
            PostTarget.remote_id == thread_id,
            PostTarget.published_at.is_not(None),
        )
        .limit(1)
    )


def on_fresh_post(now: datetime):
    """SQL: a comment on a post that went out in the last 24 hours."""
    return and_(InboxItem.kind == "comment", InboxItem.post_at >= now - FRESH)


def is_fresh(item: InboxItem, now: datetime) -> bool:
    """An open comment from someone else on a post that went out in the last 24 hours."""
    return (
        item.kind == "comment"
        and item.direction == "incoming"
        and item.status == "open"
        and item.post_at is not None
        and now - as_utc(item.post_at) <= FRESH
    )


async def fresh_count(db: AsyncSession, brand_id: int, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    return (
        await db.scalar(
            select(func.count(InboxItem.id)).where(
                InboxItem.brand_id == brand_id,
                InboxItem.direction == "incoming",
                InboxItem.status == "open",
                on_fresh_post(now),
            )
        )
        or 0
    )


async def score(db: AsyncSession, brand: Brand, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    rows = (
        await db.execute(
            select(InboxItem.received_at, InboxItem.post_at, InboxItem.replied_at).where(
                InboxItem.brand_id == brand.id,
                InboxItem.kind == "comment",
                InboxItem.direction == "incoming",
                InboxItem.status != "archived",
                or_(InboxItem.intent.is_(None), InboxItem.intent != "spam"),
                InboxItem.received_at >= now - timedelta(days=SCORE_DAYS),
            )
        )
    ).all()
    comments = unknown = fast = 0
    minutes: list[float] = []
    for received, posted, replied in rows:
        if posted is None:
            unknown += 1
            continue
        received, posted = as_utc(received), as_utc(posted)
        if received - posted > FRESH:
            continue  # came in after the post's first day
        if replied is None and now - received < FAST:
            continue  # still in time, so it says nothing yet
        comments += 1
        if replied is not None:
            took = max(timedelta(0), as_utc(replied) - received)
            minutes.append(took.total_seconds() / 60)
            fast += took <= FAST
    ready = comments >= MIN_COMMENTS
    return {
        "days": SCORE_DAYS,
        "fresh_hours": int(FRESH.total_seconds() // 3600),
        "fast_hours": int(FAST.total_seconds() // 3600),
        "min_comments": MIN_COMMENTS,
        "comments": comments,
        "answered": len(minutes),
        "within_2h": fast,
        "median_minutes": round(statistics.median(minutes)) if minutes else None,
        "unknown": unknown,
        "score": round(100 * fast / comments) if ready else None,
        "status": "ready" if ready else "learning",
    }
