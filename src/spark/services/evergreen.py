"""Evergreen posts: published posts marked to come back every N days, into empty queue slots.

A copy is made only when the original (or its latest copy) went out more than `recycle_every_days`
ago, no copy is already waiting and the post's end date (if any) has not passed. The copy follows
the brand's approval setting. With `evergreen_rewrite` on, the AI writes the copy from a new angle
and it waits as a draft with a suggested time, since nobody has read the new text yet; without an
AI key the copy keeps the same text, as before.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from spark.models import Brand, Post, PostStatus, PostTarget
from spark.services import activity, scheduler
from spark.services import ai as ai_svc
from spark.services.publisher import as_utc

log = logging.getLogger("spark.evergreen")
WAITING = (PostStatus.scheduled, PostStatus.pending_approval, PostStatus.publishing)


async def due_posts(db: AsyncSession, brand: Brand, now: datetime) -> list[Post]:
    rows = (
        (
            await db.execute(
                select(Post)
                .options(selectinload(Post.targets))
                .where(
                    Post.brand_id == brand.id,
                    Post.evergreen.is_(True),
                    Post.status == PostStatus.published,
                    Post.recycled_from_id.is_(None),
                    Post.is_autosave.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    due = []
    today = now.astimezone(ZoneInfo(brand.timezone)).date()
    for p in rows:
        every = p.recycle_every_days or 0
        if every <= 0 or (p.evergreen_until and today > p.evergreen_until):
            continue
        copies = (
            (
                await db.execute(
                    # only its own comebacks count; drafts made from the winners card do not
                    select(Post).where(Post.recycled_from_id == p.id, Post.source == "evergreen")
                )
            )
            .scalars()
            .all()
        )
        if any(c.status in WAITING or c.status == PostStatus.draft for c in copies):
            continue
        last = max(
            [as_utc(p.scheduled_at) or as_utc(p.created_at)]
            + [as_utc(c.scheduled_at) for c in copies if c.scheduled_at]
            + ([as_utc(p.evergreen_last_at)] if p.evergreen_last_at else [])
        )
        if last and now - last >= timedelta(days=every):
            due.append(p)
    return due


async def _new_angle(brand: Brand, src: Post, ai) -> str | None:
    """The AI's new take on the post, or None when there is no AI or it failed."""
    if ai is None:
        return None
    platform = src.targets[0].account.platform if src.targets else None
    try:
        text = (await ai.rewrite(brand, src.content, ai_svc.NEW_ANGLE, platform)).strip()
    except Exception as e:  # no key, a refusal, the network: the copy keeps its text
        log.info("Evergreen: no new angle for post %s (%s); keeping the text", src.id, e)
        return None
    return text or None


def _ai():
    try:
        return ai_svc.ContentAI()
    except ai_svc.AIUnavailable as e:
        log.info("Evergreen: no AI for new angles (%s); copies keep their text", e)
        return None


async def _copy(db: AsyncSession, brand: Brand, src: Post, now: datetime, text: str | None) -> bool:
    """One comeback of `src`: the same text scheduled, or `text` (a new angle) as a draft."""
    live = [t for t in src.targets if t.account is not None and t.account.is_active]
    src.evergreen_last_at = now
    if not live:  # every channel it went to is switched off
        return False
    copy = Post(
        brand_id=brand.id,
        author_id=src.author_id,
        content=text or src.content,
        link=src.link,
        media_ids=list(src.media_ids or []),
        campaign_id=src.campaign_id,
        pillar_id=src.pillar_id,
        source="evergreen",
        recycled_from_id=src.id,
    )
    copy.targets = [
        PostTarget(
            account_id=t.account_id,
            # a new angle replaces the per-channel versions of the old text
            content_override=None if text else t.content_override,
            first_comment=t.first_comment,
            thread=[] if text else list(t.thread or []),
            post_type=t.post_type or "post",
            options=dict(t.options or {}),
        )
        for t in live
    ]
    db.add(copy)
    await db.flush()
    when = await scheduler.next_free_slot(
        db, brand, now, account_ids=[t.account_id for t in copy.targets]
    )
    if text:
        copy.status, copy.proposed_for = PostStatus.draft, when
        for t in copy.targets:
            t.status = PostStatus.draft
        activity.record(
            db,
            brand.id,
            None,
            "drafted",
            "post",
            copy.id,
            "A new angle on an evergreen post, waiting for review",
            actor_name="Spark (evergreen)",
        )
        log.info("Evergreen: new angle on post %s of %s as a draft", src.id, brand.slug)
    else:
        status = PostStatus.pending_approval if brand.require_approval else PostStatus.scheduled
        copy.scheduled_at = when
        copy.status = status
        for t in copy.targets:
            t.status, t.scheduled_at = status, when
        log.info("Evergreen: recycled post %s of %s for %s", src.id, brand.slug, when.isoformat())
    return True


async def recycle(db: AsyncSession, now: datetime | None = None, per_brand: int = 3) -> int:
    """Make copies for every brand's due evergreen posts. Returns how many were made. Each brand
    is saved on its own, so one brand's trouble does not undo the others."""
    now = now or datetime.now(UTC)
    made = 0
    ai, ai_tried = None, False
    for bid in list((await db.execute(select(Brand.id).order_by(Brand.id))).scalars()):
        try:
            brand = await db.get(Brand, bid)
            n = 0
            for src in (await due_posts(db, brand, now))[:per_brand]:
                text = None
                if src.evergreen_rewrite:
                    if not ai_tried:
                        ai, ai_tried = _ai(), True
                    text = await _new_angle(brand, src, ai)
                n += await _copy(db, brand, src, now, text)
            await db.commit()
            made += n
        except Exception:
            log.exception("Evergreen: brand %s failed", bid)
            await db.rollback()
    return made
