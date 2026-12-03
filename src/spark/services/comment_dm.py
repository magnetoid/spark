"""Comment messages: a keyword comment on Instagram or Facebook gets one private message back.

Sensitive, so it runs only while both switches are on (`gates.allowed(brand, "comment_dm")`).
Spark sends each message itself through Zernio's private reply, so every limit is checked before
each message, in this order:

- the comment came in while the automation was on, and is under 7 days old (Meta's rule)
- a comment gets one message ever (`automation_sends` is unique per comment)
- the message still passes the brand's guardrails, or the automation pauses
- the channel sent fewer than the daily cap in the last 24 hours, or the automation pauses
- the person got no message from this channel in the last 24 hours, or the comment is skipped

Every message leaves an activity log entry. A rate limit leaves the comment for the next run; a
timeout or a 5xx is recorded as "unknown" and never retried, so nobody gets the same message twice.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from spark.config import get_settings
from spark.models import (
    AutomationSend,
    Brand,
    CommentAutomation,
    InboxItem,
    SocialAccount,
)
from spark.platforms.base import NotAvailable, PlatformError
from spark.platforms.zernio import ZernioAdapter
from spark.services import activity, gates, guardrails, outbox
from spark.services.publisher import as_utc

log = logging.getLogger(__name__)

FEATURE = "comment_dm"
PLATFORMS = ("instagram", "facebook")
WINDOW = timedelta(days=7)
COOLDOWN = timedelta(hours=24)
BATCH = 200
COUNTED = ("sent", "unknown")  # an unknown outcome most likely went out
STATUS = re.compile(r"^(\d{3}):")


def keywords(raw: list[str]) -> list[str]:
    out: list[str] = []
    for k in raw:
        k = " ".join(str(k).split())[:60]
        if k and k.lower() not in (x.lower() for x in out):
            out.append(k)
    return out[:20]


def matches(auto: CommentAutomation, text: str) -> bool:
    low = " ".join((text or "").lower().split())
    for k in auto.keywords or []:
        k = " ".join(str(k).lower().split())
        if not k:
            continue
        if auto.match_mode == "exact":
            if low.strip(" .,!?") == k:
                return True
        elif auto.match_mode == "contains":
            if k in low:
                return True
        elif re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", low):
            return True
    return False


def render(auto: CommentAutomation, item: InboxItem) -> str:
    first = (item.author_name or "").split(" ")[0] or "there"
    return auto.message.replace("{name}", first)


async def sent_since(
    db: AsyncSession, account_id: int, since: datetime, person: str | None = None
) -> int:
    q = select(func.count(AutomationSend.id)).where(
        AutomationSend.account_id == account_id,
        AutomationSend.status.in_(COUNTED),
        AutomationSend.created_at >= since,
    )
    if person is not None:
        q = q.where(AutomationSend.person == person)
    return await db.scalar(q) or 0


def _status(e: Exception) -> int | None:
    m = STATUS.match(str(e))
    return int(m.group(1)) if m else None


async def pause(
    db: AsyncSession, brand: Brand, auto: CommentAutomation, acc: SocialAccount, reason: str
) -> None:
    cap = get_settings().comment_dm_daily_cap
    auto.enabled, auto.paused_reason = False, reason
    outbox.emit(
        db,
        brand.id,
        "automation.paused",
        {
            "automation": {"id": auto.id, "name": auto.name},
            "channel": {"id": acc.id, "handle": acc.handle, "platform": acc.platform},
            "reason": reason,
            "cap": cap,
        },
    )
    why = f"daily limit of {cap} reached" if reason == "daily_cap" else "breaks the guardrails"
    activity.record(
        db, brand.id, None, "paused", "comment_automation", auto.id, f"{auto.name}: {why}"
    )


def _row(auto, item, who, status, *, now, reason=None, message="", remote_id=None):
    return AutomationSend(
        brand_id=auto.brand_id,
        account_id=auto.account_id,
        automation_id=auto.id,
        inbox_item_id=item.id,
        person=who,
        status=status,
        reason=reason,
        message=message,
        remote_id=remote_id,
        created_at=now,
    )


async def _candidates(db: AsyncSession, auto: CommentAutomation, now: datetime) -> list[InboxItem]:
    since = max(as_utc(auto.active_since), now - WINDOW)
    done = select(AutomationSend.inbox_item_id)
    return list(
        (
            await db.execute(
                select(InboxItem)
                .where(
                    InboxItem.account_id == auto.account_id,
                    InboxItem.kind == "comment",
                    InboxItem.direction == "incoming",
                    InboxItem.received_at >= since,
                    InboxItem.id.not_in(done),
                )
                .order_by(InboxItem.received_at, InboxItem.id)
                .limit(BATCH)
            )
        ).scalars()
    )


async def run(
    db: AsyncSession, now: datetime | None = None, adapter: ZernioAdapter | None = None
) -> dict:
    """One pass over every automation that is on. Returns counts for logs and tests."""
    now = now or datetime.now(UTC)
    out = {"sent": 0, "skipped": 0, "failed": 0}
    if not gates.install_allows(FEATURE):
        # while the install says no, the clock stays at now: turning it back on never answers
        # the comments that came in meanwhile
        await db.execute(
            update(CommentAutomation)
            .where(CommentAutomation.enabled.is_(True))
            .values(active_since=now)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        return out
    autos = (
        await db.execute(
            select(CommentAutomation)
            .where(CommentAutomation.enabled.is_(True))
            .order_by(CommentAutomation.id)
        )
    ).scalars()
    adapter = adapter or ZernioAdapter()
    cap = get_settings().comment_dm_daily_cap
    stopped: set[int] = set()  # channels Zernio asked to slow down for this run
    seen: set[int] = set()  # a comment two automations match goes to the first only
    for auto in list(autos):
        brand = await db.get(Brand, auto.brand_id)
        acc = await db.get(SocialAccount, auto.account_id)
        if brand is not None and not gates.brand_allows(brand, FEATURE):
            auto.active_since = now  # the same for the brand's own switch
            continue
        if (
            brand is None
            or acc is None
            or acc.id in stopped
            or acc.platform not in PLATFORMS
            or acc.provider != "zernio"
            or not acc.is_active
            or auto.active_since is None
        ):
            continue
        for item in await _candidates(db, auto, now):
            if item.id in seen or not matches(auto, item.text):
                continue
            seen.add(item.id)
            who = item.author_external_id or item.author_handle
            if not who:
                db.add(_row(auto, item, "", "skipped", now=now, reason="unknown_person"))
                out["skipped"] += 1
                continue
            if guardrails.check(brand, auto.message)[0]:
                await pause(db, brand, auto, acc, "guardrails")
                break
            if await sent_since(db, acc.id, now - timedelta(hours=24)) >= cap:
                await pause(db, brand, auto, acc, "daily_cap")
                break
            if await sent_since(db, acc.id, now - COOLDOWN, who):
                db.add(_row(auto, item, who, "skipped", now=now, reason="cooldown"))
                out["skipped"] += 1
                await db.flush()
                continue
            text = render(auto, item)
            try:
                res = await adapter.private_reply(
                    item.thread_id or "",
                    item.external_id,
                    acc.external_id,
                    text,
                    key=f"spark-dm-{item.id}",
                )
            except (PlatformError, httpx.HTTPError) as e:
                code = _status(e)
                if isinstance(e, NotAvailable) or code == 429:
                    stopped.add(acc.id)  # try again next run
                    break
                status = "failed" if code is not None and code < 500 else "unknown"
                log.warning("Comment message for inbox item %s: %s", item.id, e)
                db.add(_row(auto, item, who, status, now=now, reason=str(e)[:300], message=text))
                out["failed"] += 1
                await db.commit()
                continue
            db.add(
                _row(auto, item, who, "sent", now=now, message=text, remote_id=res.get("messageId"))
            )
            activity.record(
                db,
                brand.id,
                None,
                "sent a comment message to",
                "inbox_item",
                item.id,
                f"{item.author_name}: {item.text[:80]}",
                {"automation": auto.id},
            )
            out["sent"] += 1
            await db.commit()  # kept at once: a crash after this must not send it again
    await db.commit()
    return out
