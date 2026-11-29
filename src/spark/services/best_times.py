"""Best times to post, done honestly.

When a post goes out moves its results much less than what it says, so this stays modest:

- Each channel is compared with its own usual: the median engagement rate of its posts in the
  last 90 days (posts seen by fewer than 20 people are left out, their rates mean little). A
  post's lift is its rate over that usual, which also makes channels on different networks
  comparable.
- A weekday and hour (in the brand's timezone) is rated by the median lift of its posts, and only
  once five posts went out then. A channel needs two rated times before one can be called better.
- A time "stands out" only when it is at least a tenth above the channel's usual; otherwise the
  answer is that the times do about the same.
- Channels without two rated times fall back to the brand: every active channel's posts, each
  measured against its own channel's usual.

The Analytics card, the `best_posting_times` MCP tool and the analytics list all read `find`.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.models import Brand, SocialAccount
from spark.services.analytics import _latest_metrics, rate
from spark.services.publisher import as_utc

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WINDOW_DAYS = 90
MIN_POSTS = 5  # per weekday and hour, and for a channel's usual
MIN_SEEN = 20
STANDS_OUT = 1.10  # a tenth above the usual
CHANNEL_TOP = 3
BRAND_TOP = 5


def _slots(points: list[tuple[int, int, float, float]], top: int, with_rate: bool) -> dict:
    """points: (weekday, hour, lift, rate). The rated times, best first, and what they add up to."""
    by: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
    for weekday, hour, lift, r in points:
        by[(weekday, hour)].append((lift, r))
    rated = sorted(
        (
            {
                "weekday": d,
                "hour": h,
                "posts": len(v),
                "vs_usual": round(statistics.median(lift for lift, _ in v), 2),
                "engagement_rate_pct": round(statistics.median(r for _, r in v), 2)
                if with_rate
                else None,
            }
            for (d, h), v in by.items()
            if len(v) >= MIN_POSTS
        ),
        key=lambda s: (-s["vs_usual"], -s["posts"], s["weekday"], s["hour"]),
    )
    ready = len(rated) >= 2
    return {
        "posts": len(points),
        "status": "ready" if ready else "learning",
        "slots_rated": len(rated),
        "slots": rated[:top] if ready else [],
        "clear": ready and rated[0]["vs_usual"] >= STANDS_OUT,
    }


async def find(db: AsyncSession, brand: Brand, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    zone = ZoneInfo(brand.timezone or "UTC")
    accounts = list(
        (
            await db.execute(
                select(SocialAccount)
                .where(SocialAccount.brand_id == brand.id, SocialAccount.is_active.is_(True))
                .order_by(SocialAccount.platform, SocialAccount.handle)
            )
        ).scalars()
    )
    rows = await _latest_metrics(db, brand.id, now - timedelta(days=WINDOW_DAYS), until=now)
    per: dict[int, list[tuple[int, int, float]]] = defaultdict(list)
    for m, t, a in rows:
        if m.seen < MIN_SEEN or t.published_at is None:
            continue
        local = as_utc(t.published_at).astimezone(zone)
        per[a.id].append((local.weekday(), local.hour, rate(m.engagements, m.seen)))

    channels, everyone = [], []
    for acc in accounts:
        posts = per.get(acc.id, [])
        usual = statistics.median(r for *_, r in posts) if len(posts) >= MIN_POSTS else None
        points = [(d, h, r / usual, r) for d, h, r in posts] if usual else []
        if usual:
            everyone += points
        summary = _slots(points, CHANNEL_TOP, with_rate=True)
        channels.append(
            {
                "account_id": acc.id,
                "platform": acc.platform,
                "handle": acc.handle,
                **summary,
                "posts": len(posts),
                "usual_rate_pct": round(usual, 2) if usual else None,
            }
        )
    return {
        "days": WINDOW_DAYS,
        "min_posts": MIN_POSTS,
        "timezone": brand.timezone or "UTC",
        "stands_out_pct": round((STANDS_OUT - 1) * 100),
        "channels": channels,
        "brand": _slots(everyone, BRAND_TOP, with_rate=False),
    }


def vs_usual_text(v: float) -> str:
    """1.5 -> "+50%", 0.8 -> "-20%"."""
    return f"{round((v - 1) * 100):+d}%"
