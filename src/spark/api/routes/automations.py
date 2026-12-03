"""Comment messages: keyword comments answered with one private message. Owners only, and only
while the install allows it and the brand's own switch is on (see `services/gates.py`)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.api import deps
from spark.api.errors import ApiError, not_found
from spark.api.schemas import (
    AutomationIn,
    AutomationOut,
    AutomationSendOut,
    AutomationsOut,
    AutomationUpdate,
    SensitiveSwitchIn,
)
from spark.config import get_settings
from spark.db import get_db
from spark.models import AutomationSend, Brand, CommentAutomation, InboxItem, SocialAccount
from spark.services import activity, gates, guardrails, links
from spark.services import comment_dm as svc

router = APIRouter(prefix="/brands/{brand_id}/automations", tags=["automations"])
FEATURE = svc.FEATURE
RECENT = 50


def _feature_off(brand: Brand) -> ApiError:
    if not gates.install_allows(FEATURE):
        why = "Comment messages are not allowed on this Spark install (Settings → Connectors → Sensitive features)."
    else:
        why = "Comment messages are turned off for this brand. Turn them on first."
    return ApiError(403, "feature_off", why)


async def _out(db: AsyncSession, a: CommentAutomation) -> AutomationOut:
    acc = await db.get(SocialAccount, a.account_id)
    day = datetime.now(UTC) - timedelta(hours=24)
    sent = select(func.count(AutomationSend.id)).where(
        AutomationSend.automation_id == a.id, AutomationSend.status.in_(svc.COUNTED)
    )
    return AutomationOut(
        id=a.id,
        account_id=a.account_id,
        handle=acc.handle if acc else "",
        platform=acc.platform if acc else "",
        name=a.name,
        keywords=list(a.keywords or []),
        match_mode=a.match_mode,
        message=a.message,
        enabled=a.enabled,
        paused_reason=a.paused_reason,
        sent_today=await db.scalar(sent.where(AutomationSend.created_at >= day)) or 0,
        sent_total=await db.scalar(sent) or 0,
        created_at=a.created_at,
    )


async def _state(db: AsyncSession, brand: Brand) -> AutomationsOut:
    autos = (
        await db.execute(
            select(CommentAutomation)
            .where(CommentAutomation.brand_id == brand.id)
            .order_by(CommentAutomation.id)
        )
    ).scalars()
    rows = (
        await db.execute(
            select(AutomationSend, InboxItem, SocialAccount, CommentAutomation.name)
            .join(InboxItem, InboxItem.id == AutomationSend.inbox_item_id)
            .join(SocialAccount, SocialAccount.id == AutomationSend.account_id)
            .outerjoin(CommentAutomation, CommentAutomation.id == AutomationSend.automation_id)
            .where(AutomationSend.brand_id == brand.id)
            .order_by(AutomationSend.id.desc())
            .limit(RECENT)
        )
    ).all()
    return AutomationsOut(
        available=gates.install_allows(FEATURE),
        enabled=gates.brand_allows(brand, FEATURE),
        daily_cap=get_settings().comment_dm_daily_cap,
        automations=[await _out(db, a) for a in autos],
        recent=[
            AutomationSendOut(
                id=s.id,
                automation_id=s.automation_id,
                automation=name,
                handle=acc.handle,
                author=item.author_name,
                comment=item.text[:300],
                status=s.status,
                reason=s.reason,
                message=s.message,
                created_at=s.created_at,
            )
            for s, item, acc, name in rows
        ],
    )


async def _message(db: AsyncSession, brand: Brand, acc: SocialAccount, text: str) -> str:
    text = text.strip()
    problems, _ = guardrails.check(brand, text)
    if problems:
        raise ApiError(422, "guardrails", "; ".join(problems))
    if brand.auto_shorten_links:  # clicks from the message count like clicks from posts
        text = await links.shorten_in_text(db, brand, text, source=acc.platform)
    return text


def _keywords(raw: list[str]) -> list[str]:
    kws = svc.keywords(raw)
    if not kws:
        raise ApiError(422, "no_keywords", "Add at least one keyword a comment needs to have")
    return kws


@router.get("", response_model=AutomationsOut)
async def automations(
    db: AsyncSession = Depends(get_db), ctx: deps.BrandCtx = Depends(deps.owner_brand)
):
    return await _state(db, ctx.brand)


@router.put("/switch", response_model=AutomationsOut)
async def switch(
    body: SensitiveSwitchIn,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.owner_brand),
):
    """The brand's own switch: off stops every automation at once."""
    if body.enabled and not gates.install_allows(FEATURE):
        raise _feature_off(ctx.brand)
    if gates.brand_allows(ctx.brand, FEATURE) != body.enabled:
        gates.set_brand(ctx.brand, FEATURE, body.enabled)
        if body.enabled:  # comments from while it was off never get a message
            now = datetime.now(UTC)
            for a in (
                await db.execute(
                    select(CommentAutomation).where(CommentAutomation.brand_id == ctx.brand.id)
                )
            ).scalars():
                a.active_since = now
        activity.record(
            db,
            ctx.brand.id,
            ctx.user,
            "turned on" if body.enabled else "turned off",
            "comment_dm",
            None,
            "Comment messages",
        )
        await db.commit()
    return await _state(db, ctx.brand)


@router.post("", response_model=AutomationOut, status_code=201)
async def create(
    body: AutomationIn,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.owner_brand),
):
    if not gates.allowed(ctx.brand, FEATURE):
        raise _feature_off(ctx.brand)
    acc = await db.get(SocialAccount, body.account_id)
    if acc is None or acc.brand_id != ctx.brand.id:
        raise not_found("Channel not found")
    if acc.platform not in svc.PLATFORMS or acc.provider != "zernio":
        raise ApiError(
            422,
            "unsupported_channel",
            "Comment messages work on Instagram and Facebook channels connected through Zernio",
        )
    a = CommentAutomation(
        brand_id=ctx.brand.id,
        account_id=acc.id,
        name=body.name.strip(),
        keywords=_keywords(body.keywords),
        match_mode=body.match_mode,
        message=await _message(db, ctx.brand, acc, body.message),
        enabled=body.enabled,
        active_since=datetime.now(UTC) if body.enabled else None,
        created_by_id=ctx.user.id,
    )
    db.add(a)
    await db.flush()
    activity.record(
        db,
        ctx.brand.id,
        ctx.user,
        "created",
        "comment_automation",
        a.id,
        f"{a.name} on {acc.handle}",
    )
    await db.commit()
    return await _out(db, a)


async def _get(db: AsyncSession, brand: Brand, automation_id: int) -> CommentAutomation:
    a = await db.get(CommentAutomation, automation_id)
    if a is None or a.brand_id != brand.id:
        raise not_found("Automation not found")
    return a


@router.patch("/{automation_id}", response_model=AutomationOut)
async def update(
    automation_id: int,
    body: AutomationUpdate,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.owner_brand),
):
    a = await _get(db, ctx.brand, automation_id)
    data = body.model_dump(exclude_unset=True)
    turning_off = data.keys() <= {"enabled"} and data.get("enabled") is False
    if not turning_off and not gates.allowed(ctx.brand, FEATURE):
        raise _feature_off(ctx.brand)  # stopping one always works; changing it needs the switches
    acc = await db.get(SocialAccount, a.account_id)
    if data.get("name"):
        a.name = data["name"].strip()
    if data.get("keywords") is not None:
        a.keywords = _keywords(data["keywords"])
    if data.get("match_mode"):
        a.match_mode = data["match_mode"]
    if data.get("message"):
        a.message = await _message(db, ctx.brand, acc, data["message"])
    if data.get("enabled") is not None and data["enabled"] != a.enabled:
        a.enabled = data["enabled"]
        if a.enabled:  # comments from while it was off never get a message
            a.active_since, a.paused_reason = datetime.now(UTC), None
    activity.record(
        db,
        ctx.brand.id,
        ctx.user,
        "updated",
        "comment_automation",
        a.id,
        f"{a.name}: {', '.join(data)}",
    )
    await db.commit()
    return await _out(db, a)


@router.delete("/{automation_id}", status_code=204)
async def delete(
    automation_id: int,
    db: AsyncSession = Depends(get_db),
    ctx: deps.BrandCtx = Depends(deps.owner_brand),
):
    a = await _get(db, ctx.brand, automation_id)
    activity.record(db, ctx.brand.id, ctx.user, "deleted", "comment_automation", a.id, a.name)
    await db.delete(a)
    await db.commit()
    return Response(status_code=204)
