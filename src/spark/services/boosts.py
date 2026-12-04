"""Boosts: pay to promote a published Instagram or Facebook post through Zernio Ads.

Sensitive, so off unless both switches are on (`gates.allowed(brand, "boost")`). Editors and
owners ask; money moves only when an owner approves, typing the amount to confirm. Each boost is a
lifetime budget with an end date, so what it can spend is known up front, and it must fit the
brand's caps per boost and per month (approved, running and ended boosts count). Before anything
is spent Zernio's validateOnly dry run checks it. The real boost goes out once with an
idempotency key and is never retried on its own: an unconfirmed one waits for a person.

No MCP tool and no agent path can reach this module.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.models import Boost, Brand, Post, PostStatus, PostTarget, SocialAccount, User
from spark.platforms.base import PlatformError
from spark.platforms.zernio import ZernioAdapter
from spark.services import activity, outbox
from spark.services.review import _short

log = logging.getLogger(__name__)

FEATURE = "boost"
PLATFORMS = ("instagram", "facebook")  # Zernio's dry run (validateOnly) is Meta only
GOALS = ("engagement", "awareness", "video_views")
DEFAULTS = {"ad_account_id": None, "currency": "USD", "max_per_boost": 0, "max_per_month": 0}
ENDED = {"completed": "ended", "cancelled": "ended", "rejected": "rejected", "error": "failed"}
STATUS = re.compile(r"^(\d{3}):")


class BoostError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def settings(brand: Brand) -> dict:
    return {**DEFAULTS, **((brand.agent_config or {}).get("boost") or {})}


def save_settings(brand: Brand, values: dict) -> None:
    cfg = dict(brand.agent_config or {})
    cfg["boost"] = {k: values[k] for k in DEFAULTS}
    brand.agent_config = cfg


def money(cur: str, amount: float) -> str:
    return f"{cur} {amount:g}"


async def committed(db: AsyncSession, brand: Brand, now: datetime | None = None) -> int:
    """What approved, running and ended boosts may spend this month (the brand's own month)."""
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(brand.timezone))
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    return (
        await db.scalar(
            select(func.coalesce(func.sum(Boost.amount), 0)).where(
                Boost.brand_id == brand.id,
                Boost.status.in_(Boost.COMMITTED),
                Boost.created_at >= start,
            )
        )
        or 0
    )


async def check_caps(db: AsyncSession, brand: Brand, amount: int) -> None:
    s = settings(brand)
    cur = s["currency"]
    if amount > s["max_per_boost"]:
        raise BoostError(
            422,
            "over_cap",
            f"A boost for {brand.name} can be at most {money(cur, s['max_per_boost'])}.",
        )
    left = max(0, s["max_per_month"] - await committed(db, brand))
    if amount > left:
        raise BoostError(
            422,
            "over_cap",
            f"That is over the monthly limit: {money(cur, left)} left this month.",
        )


async def info(db: AsyncSession, b: Boost) -> dict:
    t = await db.get(PostTarget, b.target_id) if b.target_id else None
    acc = await db.get(SocialAccount, b.account_id) if b.account_id else None
    post = await db.get(Post, t.post_id) if t else None
    asked = await db.get(User, b.requested_by_id) if b.requested_by_id else None
    ok = await db.get(User, b.approved_by_id) if b.approved_by_id else None
    return {
        "post_text": _short(
            (t.content_override if t else None) or (post.content if post else ""), 120
        ),
        "handle": acc.handle if acc else "",
        "platform": acc.platform if acc else "",
        "url": t.remote_url if t else None,
        "requested_by": asked.name if asked else None,
        "approved_by": ok.name if ok else None,
    }


async def request(
    db: AsyncSession,
    brand: Brand,
    user: User,
    target_id: int,
    *,
    amount: int,
    days: int,
    goal: str,
    countries: list[str],
) -> Boost:
    t = await db.get(PostTarget, target_id)
    acc = await db.get(SocialAccount, t.account_id) if t else None
    if t is None or acc is None or acc.brand_id != brand.id:
        raise BoostError(404, "not_found", "Post not found")
    if acc.platform not in PLATFORMS or acc.provider != "zernio":
        raise BoostError(
            422,
            "unsupported_channel",
            "Boosts work on Instagram and Facebook posts published through Zernio",
        )
    if t.status != PostStatus.published or not t.remote_id:
        raise BoostError(422, "not_published", "Only a published post can be boosted")
    s = settings(brand)
    if not s["ad_account_id"]:
        raise BoostError(422, "no_ad_account", "An owner sets the ad account first")
    await check_caps(db, brand, amount)
    b = Boost(
        brand_id=brand.id,
        target_id=t.id,
        account_id=acc.id,
        ad_account_id=s["ad_account_id"],
        amount=amount,
        currency=s["currency"],
        days=days,
        goal=goal,
        countries=countries,
        status="requested",
        requested_by_id=user.id,
    )
    db.add(b)
    await db.flush()
    i = await info(db, b)
    outbox.emit(
        db,
        brand.id,
        "boost.requested",
        {
            "boost": {"id": b.id, "amount": amount, "currency": b.currency, "days": days},
            "post": {"text": i["post_text"], "handle": i["handle"], "url": i["url"]},
            "requested_by": user.name,
        },
    )
    activity.record(
        db,
        brand.id,
        user,
        "asked to boost",
        "boost",
        b.id,
        f"{money(b.currency, amount)} over {days} days: {i['post_text'][:60]}",
    )
    return b


def _body(b: Boost, acc: SocialAccount, t: PostTarget, now: datetime) -> dict:
    body = {
        "accountId": acc.external_id,
        "adAccountId": b.ad_account_id,
        "name": f"Spark boost {b.id}",
        "goal": b.goal,
        "postId": t.remote_id,
        "budgetAmount": b.amount,
        "budgetType": "lifetime",
        "currency": b.currency,
        "startDate": now.isoformat(),
        "endDate": (now + timedelta(days=b.days)).isoformat(),
    }
    if b.countries:
        body["targeting"] = {"countries": list(b.countries)}
    return body


async def approve(
    db: AsyncSession,
    brand: Brand,
    user: User,
    b: Boost,
    confirm_amount: int,
    adapter: ZernioAdapter | None = None,
) -> Boost:
    if b.status != "requested":
        raise BoostError(409, "not_waiting", "This boost is not waiting for approval")
    if confirm_amount != b.amount:
        raise BoostError(
            422, "confirm_mismatch", f"Type the amount, {b.amount}, to approve this boost"
        )
    t = await db.get(PostTarget, b.target_id) if b.target_id else None
    acc = await db.get(SocialAccount, b.account_id) if b.account_id else None
    if t is None or acc is None or not t.remote_id:
        raise BoostError(409, "post_gone", "The post is no longer there to boost")
    # the caps again: other boosts may have been approved since this one was asked for
    await check_caps(db, brand, b.amount)
    adapter = adapter or ZernioAdapter()
    now = datetime.now(UTC).replace(microsecond=0)
    body = _body(b, acc, t, now)
    try:
        await adapter.boost(body, key=f"spark-boost-{b.id}", validate_only=True)
    except (PlatformError, httpx.HTTPError) as e:
        b.error = f"Zernio's check failed: {e}"[:500]
        await db.commit()
        raise BoostError(422, "boost_invalid", b.error) from e
    b.status, b.approved_by_id, b.approved_at, b.error = "approved", user.id, now, None
    activity.record(
        db,
        brand.id,
        user,
        "approved",
        "boost",
        b.id,
        f"{money(b.currency, b.amount)} over {b.days} days",
    )
    await db.commit()  # approved before any money moves: a crash after this never re-sends
    try:
        res = await adapter.boost(body, key=f"spark-boost-{b.id}")
    except (PlatformError, httpx.HTTPError) as e:
        m = STATUS.match(str(e))
        code = int(m.group(1)) if m else None
        if code is not None and code < 500 and code != 429:
            b.status, b.error = "failed", f"Zernio refused the boost: {e}"[:500]
        else:  # it may have gone through: a person checks, Spark never sends it again
            b.error = (
                f"Zernio did not confirm the boost ({e}). Check Zernio Ads before anything "
                "else; Spark will not send it again."
            )[:500]
        log.warning("Boost %s: %s", b.id, e)
        await db.commit()
        return b
    ad = res.get("ad") or {}
    b.status, b.remote_id = "running", ad.get("_id") or ad.get("id")
    b.started_at, b.ends_at = now, now + timedelta(days=b.days)
    await db.commit()
    return b


async def reject(db: AsyncSession, brand: Brand, user: User, b: Boost) -> Boost:
    if b.status != "requested":
        raise BoostError(409, "not_waiting", "This boost is not waiting for approval")
    b.status = "rejected"
    activity.record(db, brand.id, user, "rejected", "boost", b.id, money(b.currency, b.amount))
    await db.commit()
    return b


async def stop(
    db: AsyncSession, brand: Brand, user: User, b: Boost, adapter: ZernioAdapter | None = None
) -> Boost:
    if b.status not in ("running", "approved"):
        raise BoostError(409, "not_running", "This boost is not running")
    if not b.remote_id:
        raise BoostError(
            409, "unconfirmed", "Spark has no ad id for this boost. Stop it in Zernio Ads."
        )
    try:
        await (adapter or ZernioAdapter()).cancel_ad(b.remote_id)
    except PlatformError as e:
        raise BoostError(502, "stop_failed", f"Zernio could not stop it: {e}") from e
    b.status, b.ended_at = "ended", datetime.now(UTC)
    activity.record(db, brand.id, user, "stopped", "boost", b.id, money(b.currency, b.amount))
    await db.commit()
    return b


def _int(v) -> int | None:
    return int(v) if isinstance(v, (int, float)) else None


async def sync(db: AsyncSession, adapter: ZernioAdapter | None = None) -> int:
    """Hourly: spend and results of running boosts, and whether they ended."""
    adapter = adapter or ZernioAdapter()
    rows = (
        await db.execute(
            select(Boost).where(Boost.status == "running", Boost.remote_id.is_not(None))
        )
    ).scalars()
    n = 0
    now = datetime.now(UTC)
    for b in list(rows):
        try:
            ad = await adapter.get_ad(b.remote_id)
        except (PlatformError, httpx.HTTPError) as e:
            log.warning("Boost %s: could not read results: %s", b.id, e)
            continue
        m = ad.get("metrics") or {}
        if isinstance(m.get("spend"), (int, float)):
            b.spend = float(m["spend"])
        b.impressions, b.reach, b.clicks = (
            _int(m.get("impressions")),
            _int(m.get("reach")),
            _int(m.get("clicks")),
        )
        status = ENDED.get(str(ad.get("status") or "").lower())
        if status:
            b.status, b.ended_at = status, now
            activity.record(
                db, b.brand_id, None, status, "boost", b.id, money(b.currency, b.amount)
            )
        b.synced_at = now
        n += 1
    await db.commit()
    return n
