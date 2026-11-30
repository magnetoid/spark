"""Leads from posts: contacts that came in from social, with the post they came from.

A lead is a contact Spark captured itself: from the bio page form, or from the inbox when someone
in the team adds a commenter or a sender to contacts. It keeps how it came in (`source_kind`) and,
when known, the published post (`source_target_id`). The bio page learns the post from the
marker that published posts add to links to it (`?p=<target id>`), or from the utm_source and
utm_content a Spark short link adds on the way. The first source sticks: a contact that already
existed is not a new lead and its source is not rewritten.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.models import Brand, Contact, ContactList, InboxItem, Post, PostTarget, SocialAccount
from spark.services import contacts, outbox
from spark.services.review import _short

KINDS = ("bio", "comment", "dm", "review", "mention")
POST_MARK = re.compile(r"^post-(\d+)$")


async def _target(db: AsyncSession, brand: Brand, target_id: int | None) -> PostTarget | None:
    if not target_id:
        return None
    t = await db.get(PostTarget, target_id)
    if t is None:
        return None
    acc = await db.get(SocialAccount, t.account_id)
    return t if acc and acc.brand_id == brand.id else None


async def target_for_item(db: AsyncSession, item: InboxItem) -> PostTarget | None:
    """The published post a comment was left on, when Spark published it."""
    if not item.thread_id or item.kind == "dm":
        return None
    return await db.scalar(
        select(PostTarget)
        .where(PostTarget.account_id == item.account_id, PostTarget.remote_id == item.thread_id)
        .limit(1)
    )


async def target_from_marker(
    db: AsyncSession,
    brand: Brand,
    p: str | None = None,
    utm_source: str | None = None,
    utm_content: str | None = None,
) -> PostTarget | None:
    """The post a visitor came from: `?p=<target id>`, or a short link's utm_content=post-<id>
    together with utm_source=<platform>."""
    if p and str(p).isdigit():
        return await _target(db, brand, int(p))
    m = POST_MARK.match(utm_content or "")
    if not m or not utm_source:
        return None
    return await db.scalar(
        select(PostTarget)
        .join(SocialAccount, SocialAccount.id == PostTarget.account_id)
        .where(
            PostTarget.post_id == int(m.group(1)),
            SocialAccount.brand_id == brand.id,
            SocialAccount.platform == utm_source,
        )
        .limit(1)
    )


async def post_info(db: AsyncSession, target: PostTarget | None) -> dict | None:
    if target is None:
        return None
    acc = await db.get(SocialAccount, target.account_id)
    post = await db.get(Post, target.post_id)
    return {
        "post_id": target.post_id,
        "target_id": target.id,
        "handle": acc.handle if acc else "",
        "platform": acc.platform if acc else "",
        "text": _short((target.content_override or (post.content if post else "")), 120),
        "url": target.remote_url,
    }


async def source_posts(db: AsyncSession, items: list[Contact]) -> dict[int, dict]:
    """The post behind each lead in `items`, by target id."""
    ids = {c.source_target_id for c in items if c.source_target_id}
    out = {}
    for tid in ids:
        if info := await post_info(db, await db.get(PostTarget, tid)):
            out[tid] = info
    return out


async def capture(
    db: AsyncSession,
    brand: Brand,
    email: str,
    *,
    first: str = "",
    last: str = "",
    kind: str,
    target: PostTarget | None,
    lists: list[ContactList] | None = None,
) -> tuple[Contact | None, bool]:
    """Add or refresh a contact. Returns (contact, created); None when the email is not one."""
    email = (email or "").strip().lower()
    existing = await db.scalar(
        select(Contact.id).where(Contact.brand_id == brand.id, Contact.email == email)
    )
    source = "bio" if kind == "bio" else "inbox"
    c = await contacts.upsert(db, brand, email, first, last, source=source, lists=lists)
    if c is None:
        return None, False
    if existing is not None:
        return c, False
    c.source_kind = kind
    c.source_target_id = target.id if target else None
    await db.flush()
    name = " ".join(x for x in (c.first_name, c.last_name) if x)
    outbox.emit(
        db,
        brand.id,
        "lead.captured",
        {
            "contact": {"id": c.id, "email": c.email, "name": name},
            "source": kind,
            "post": await post_info(db, target),
        },
    )
    return c, True


async def counts(db: AsyncSession, brand_id: int, since, until=None) -> dict:
    """Leads captured in a window: all, and per published post target."""
    q = select(Contact.source_target_id, func.count(Contact.id)).where(
        Contact.brand_id == brand_id,
        Contact.source_kind.is_not(None),
        Contact.created_at >= since,
    )
    if until is not None:
        q = q.where(Contact.created_at < until)
    rows = (await db.execute(q.group_by(Contact.source_target_id))).all()
    return {
        "total": sum(n for _, n in rows),
        "by_target": {tid: n for tid, n in rows if tid is not None},
    }
