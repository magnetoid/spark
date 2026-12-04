"""Boosts: editors and owners ask, an owner approves by typing the amount, and only then does Zernio
spend anything. Off unless the install allows it and the brand's owner turned it on. Stopping a
running boost always works, switches or not."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.api import deps
from spark.api.errors import ApiError, not_found
from spark.api.schemas import (
    BoostablePost,
    BoostApproveIn,
    BoostIn,
    BoostOut,
    BoostSettings,
    BoostSettingsIn,
    BoostsOut,
)
from spark.db import get_db
from spark.models import Boost, Brand, Post, PostStatus, PostTarget, SocialAccount
from spark.services import activity, gates
from spark.services import boosts as svc
from spark.services.review import _short

router = APIRouter(prefix="/brands/{brand_id}/boosts", tags=["boosts"])
FEATURE = svc.FEATURE
RECENT_DAYS = 30


def _off(brand: Brand) -> ApiError:
    if not gates.install_allows(FEATURE):
        why = "Boosts are not allowed on this Spark install (Settings → Connectors → Sensitive features)."
    else:
        why = "Boosts are turned off for this brand. An owner turns them on in Settings → Boosts."
    return ApiError(403, "feature_off", why)


def _err(e: svc.BoostError) -> ApiError:
    return ApiError(e.status, e.code, e.detail)


async def _out(db: AsyncSession, b: Boost) -> BoostOut:
    return BoostOut(
        id=b.id,
        target_id=b.target_id,
        amount=b.amount,
        currency=b.currency,
        days=b.days,
        goal=b.goal,
        countries=list(b.countries or []),
        status=b.status,
        error=b.error,
        spend=b.spend,
        impressions=b.impressions,
        reach=b.reach,
        clicks=b.clicks,
        started_at=b.started_at,
        ends_at=b.ends_at,
        created_at=b.created_at,
        **await svc.info(db, b),
    )


async def _posts(db: AsyncSession, brand: Brand) -> list[BoostablePost]:
    since = datetime.now(UTC) - timedelta(days=RECENT_DAYS)
    rows = (
        await db.execute(
            select(PostTarget, SocialAccount, Post)
            .join(SocialAccount, SocialAccount.id == PostTarget.account_id)
            .join(Post, Post.id == PostTarget.post_id)
            .where(
                SocialAccount.brand_id == brand.id,
                SocialAccount.platform.in_(svc.PLATFORMS),
                SocialAccount.provider == "zernio",
                PostTarget.status == PostStatus.published,
                PostTarget.remote_id.is_not(None),
                PostTarget.published_at >= since,
            )
            .order_by(PostTarget.published_at.desc())
            .limit(50)
        )
    ).all()
    return [
        BoostablePost(
            target_id=t.id,
            handle=a.handle,
            platform=a.platform,
            text=_short(t.content_override or p.content or "", 120),
            published_at=t.published_at,
        )
        for t, a, p in rows
    ]


async def _state(db: AsyncSession, brand: Brand) -> BoostsOut:
    rows = (
        await db.execute(
            select(Boost).where(Boost.brand_id == brand.id).order_by(Boost.id.desc()).limit(100)
        )
    ).scalars()
    allowed = gates.allowed(brand, FEATURE)
    return BoostsOut(
        available=gates.install_allows(FEATURE),
        enabled=gates.brand_allows(brand, FEATURE),
        settings=BoostSettings(**svc.settings(brand)),
        committed_this_month=await svc.committed(db, brand),
        boosts=[await _out(db, b) for b in rows],
        posts=await _posts(db, brand) if allowed else [],
    )


async def _get(db: AsyncSession, brand: Brand, boost_id: int) -> Boost:
    b = await db.get(Boost, boost_id)
    if b is None or b.brand_id != brand.id:
        raise not_found("Boost not found")
    return b


@router.get("", response_model=BoostsOut)
async def list_boosts(
    db: AsyncSession = Depends(get_db), ctx: deps.BrandCtx = Depends(deps.editor_brand)
):
    return await _state(db, ctx.brand)


@router.put("/settings", response_model=BoostsOut)
async def save_settings(
    body: BoostSettingsIn,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.owner_brand),
):
    """The brand's switch, ad account and caps. Owners only; every change is logged."""
    if body.enabled and not gates.install_allows(FEATURE):
        raise _off(ctx.brand)
    was = gates.brand_allows(ctx.brand, FEATURE)
    values = body.model_dump()
    values["ad_account_id"] = (values["ad_account_id"] or "").strip() or None
    svc.save_settings(ctx.brand, values)
    gates.set_brand(ctx.brand, FEATURE, body.enabled)
    verb = "updated" if was == body.enabled else ("turned on" if body.enabled else "turned off")
    activity.record(
        db,
        ctx.brand.id,
        ctx.user,
        verb,
        "boost_settings",
        None,
        f"Boosts: {body.currency} {body.max_per_boost} a boost, {body.max_per_month} a month",
    )
    await db.commit()
    return await _state(db, ctx.brand)


@router.post("", response_model=BoostOut, status_code=201)
async def ask(
    body: BoostIn,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.editor_brand),
):
    if not gates.allowed(ctx.brand, FEATURE):
        raise _off(ctx.brand)
    try:
        b = await svc.request(
            db,
            ctx.brand,
            ctx.user,
            body.target_id,
            amount=body.amount,
            days=body.days,
            goal=body.goal,
            countries=body.countries,
        )
    except svc.BoostError as e:
        raise _err(e) from e
    await db.commit()
    return await _out(db, b)


@router.post("/{boost_id}/approve", response_model=BoostOut)
async def approve(
    boost_id: int,
    body: BoostApproveIn,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.owner_brand),
):
    """The only way money moves: an owner, both switches on, the amount typed again."""
    if not gates.allowed(ctx.brand, FEATURE):
        raise _off(ctx.brand)
    b = await _get(db, ctx.brand, boost_id)
    try:
        b = await svc.approve(db, ctx.brand, ctx.user, b, body.confirm_amount)
    except svc.BoostError as e:
        raise _err(e) from e
    return await _out(db, b)


@router.post("/{boost_id}/reject", response_model=BoostOut)
async def reject(
    boost_id: int,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.owner_brand),
):
    b = await _get(db, ctx.brand, boost_id)
    try:
        b = await svc.reject(db, ctx.brand, ctx.user, b)
    except svc.BoostError as e:
        raise _err(e) from e
    return await _out(db, b)


@router.post("/{boost_id}/stop", response_model=BoostOut)
async def stop(
    boost_id: int,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.editor_brand),
):
    """Stopping spend never needs the switches or an owner."""
    b = await _get(db, ctx.brand, boost_id)
    try:
        b = await svc.stop(db, ctx.brand, ctx.user, b)
    except svc.BoostError as e:
        raise _err(e) from e
    return await _out(db, b)
