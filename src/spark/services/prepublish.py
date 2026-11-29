"""Checks before publishing. Each one warns and never blocks: the person decides.

- images without alt text (said once for the post, since media is shared by every channel)
- more hashtags than the network rewards
- a repeat of a recent post on the same channel
- two posts on one channel too close together
- an X post with a link, which X's API charges about 13 times more for ($0.20 against $0.015)
"""

import re
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.models import Brand, Media, Post, PostStatus, PostTarget, SocialAccount
from spark.services.publisher import as_utc

URL = re.compile(r"https?://\S+|www\.\S+", re.I)
TAG = re.compile(r"(?<![\w#/&])#(\w+)", re.U)

# above this many hashtags a post tends to do worse; None means no advice for that network
HASHTAGS = {
    "instagram": 5,
    "threads": 1,
    "linkedin": 3,
    "x": 2,
    "facebook": 3,
    "tiktok": 5,
    "youtube": 3,
    "pinterest": 5,
    "bluesky": 3,
}
NAMES = {
    "instagram": "Instagram",
    "linkedin": "LinkedIn",
    "x": "X",
    "facebook": "Facebook",
    "tiktok": "TikTok",
    "youtube": "YouTube",
    "pinterest": "Pinterest",
    "bluesky": "Bluesky",
}
# posts on one channel closer than this compete with each other
GAP_MINUTES = {"x": 15, "bluesky": 15, "mastodon": 15, "threads": 30}
DEFAULT_GAP = 60
REPEAT_DAYS = 30
REPEAT_RATIO = 0.9
REPEAT_MIN_CHARS = 20
LIVE = (
    PostStatus.scheduled,
    PostStatus.pending_approval,
    PostStatus.publishing,
    PostStatus.published,
)

X_LINK = (
    "X's API charges about 13 times more to publish a post with a link. "
    "Put the link in a reply if cost matters."
)


def hashtags(text: str) -> list[str]:
    """The distinct hashtags in a text, lowercased, ignoring '#' inside links."""
    seen: list[str] = []
    for tag in TAG.findall(URL.sub(" ", text or "")):
        t = f"#{tag.lower()}"
        if t not in seen:
            seen.append(t)
    return seen


def _normal(text: str) -> str:
    words = re.sub(r"[^\w\s]", " ", URL.sub(" ", text or "").lower())
    return " ".join(words.split())


def alt_text(media: list[Media]) -> list[str]:
    images = [m for m in media if (m.content_type or "").startswith("image/")]
    missing = [m for m in images if not (m.alt_text or "").strip()]
    if not missing:
        return []
    if len(images) == 1:
        return ["The image has no alt text. Add it so screen readers can describe it."]
    return [
        f"{len(missing)} of {len(images)} images have no alt text. "
        "Add it so screen readers can describe them."
    ]


def _hashtag_note(platform: str, text: str) -> str | None:
    limit = HASHTAGS.get(platform)
    n = len(hashtags(text))
    if limit is None or n <= limit:
        return None
    if platform == "threads":
        return f"{n} hashtags. Threads uses only one topic tag per post."
    return f"{n} hashtags. On {NAMES[platform]}, more than {limit} tends to hurt more than help."


def _gap_text(minutes: int) -> str:
    return f"{minutes // 60} h" if minutes % 60 == 0 else f"{minutes} min"


async def _others(db: AsyncSession, account: SocialAccount, post_id: int | None, lo, hi):
    """Other posts on this channel going out (or gone out) between lo and hi."""
    at = func.coalesce(PostTarget.published_at, PostTarget.scheduled_at)
    q = (
        select(PostTarget, Post, at)
        .join(Post, Post.id == PostTarget.post_id)
        .where(PostTarget.account_id == account.id, PostTarget.status.in_(LIVE), at >= lo, at <= hi)
    )
    if post_id:
        q = q.where(Post.id != post_id)
    return (await db.execute(q)).all()


async def channel(
    db: AsyncSession,
    brand: Brand,
    account: SocialAccount,
    text: str,
    *,
    link: str | None = None,
    when: datetime | None = None,
    post_id: int | None = None,
    now: datetime | None = None,
) -> list[str]:
    """The warnings for one channel's version of a post."""
    now = now or datetime.now(UTC)
    out: list[str] = []
    platform = account.platform
    if note := _hashtag_note(platform, text):
        out.append(note)
    if platform == "x" and (link or URL.search(text or "")):
        out.append(X_LINK)

    mine = _normal(text)
    if len(mine) >= REPEAT_MIN_CHARS:
        span = timedelta(days=REPEAT_DAYS)
        best = None
        for t, p, at in await _others(db, account, post_id, now - span, now + span):
            ratio = SequenceMatcher(None, mine, _normal(t.content_override or p.content)).ratio()
            if ratio >= REPEAT_RATIO and (best is None or as_utc(at) > as_utc(best)):
                best = at
        if best is not None:
            day = as_utc(best).astimezone(ZoneInfo(brand.timezone))
            out.append(
                f"Almost the same as the post on this channel from {day:%b} {day.day}. "
                "Networks tend to show repeats to fewer people."
            )

    if when is not None:
        when = as_utc(when)
        gap = GAP_MINUTES.get(platform, DEFAULT_GAP)
        span = timedelta(minutes=gap)
        near = [
            as_utc(at) for _, _, at in await _others(db, account, post_id, when - span, when + span)
        ]
        near = [at for at in near if abs(at - when) < span]
        if near:
            at = min(near, key=lambda a: abs(a - when))
            minutes = round(abs((at - when).total_seconds()) / 60)
            side = "before" if at <= when else "after"
            out.append(
                f"Another post on this channel goes out {minutes} min {side} this one. "
                f"Space them at least {_gap_text(gap)} apart so they don't compete."
            )
    return out
