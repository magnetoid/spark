"""Unauthenticated endpoints: short links, email tracking, unsubscribe, bio pages."""

import base64
from datetime import UTC, datetime
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spark.db import get_db
from spark.models import (
    BioPage,
    Brand,
    Contact,
    ContactList,
    EmailSend,
    LinkClick,
    Media,
    PostTarget,
    ShortLink,
    SocialAccount,
)
from spark.services import leads
from spark.services.links import is_bot, set_utm
from spark.services.publisher import as_utc
from spark.web.deps import templates

router = APIRouter()
PIXEL = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")


async def _find_link(db: AsyncSession, code: str) -> ShortLink | None:
    link = await db.scalar(select(ShortLink).where(ShortLink.code == code))
    if link is None:  # chosen back-halves are unique without regard to case
        link = await db.scalar(select(ShortLink).where(func.lower(ShortLink.code) == code.lower()))
    return link


async def _follow(db: AsyncSession, request: Request, code: str, target_id: int | None) -> Response:
    link = await _find_link(db, code)
    if not link:
        return HTMLResponse("<h1>Link not found</h1>", 404)
    expires = as_utc(link.expires_at)
    if expires and expires <= datetime.now(UTC):
        return HTMLResponse("<h1>This link has expired</h1>", 410)
    destination = link.destination
    target = await db.get(PostTarget, target_id) if target_id else None
    account = await db.get(SocialAccount, target.account_id) if target else None
    if account is None or account.brand_id != link.brand_id:
        target = None
    else:
        destination = set_utm(
            destination, source=account.platform, content=f"post-{target.post_id}"
        )
    agent = request.headers.get("user-agent", "")
    if not is_bot(agent):
        link.clicks += 1
        db.add(
            LinkClick(
                link_id=link.id,
                target_id=target.id if target else None,
                clicked_at=datetime.now(UTC),
                referrer=request.headers.get("referer", "")[:1000] or None,
                user_agent=agent[:500] or None,
            )
        )
        await db.commit()
    return RedirectResponse(destination, 302, headers={"Cache-Control": "no-store"})


@router.get("/l/{code}")
async def short_link(code: str, request: Request, db: AsyncSession = Depends(get_db)):
    return await _follow(db, request, code, None)


@router.get("/l/{code}/{target_id}")
async def short_link_from_post(
    code: str, target_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    # A mangled suffix still reaches the destination; it just isn't tied to a post.
    return await _follow(db, request, code, int(target_id) if target_id.isdigit() else None)


@router.get("/e/o/{tok}.gif")
async def email_open(tok: str, db: AsyncSession = Depends(get_db)):
    send = await db.scalar(select(EmailSend).where(EmailSend.token == tok))
    if send and not send.opened_at:
        send.opened_at = datetime.now(UTC)
        await db.commit()
    return Response(PIXEL, media_type="image/gif", headers={"Cache-Control": "no-store"})


@router.get("/e/c/{tok}")
async def email_click(tok: str, u: str, db: AsyncSession = Depends(get_db)):
    send = await db.scalar(select(EmailSend).where(EmailSend.token == tok))
    if send:
        now = datetime.now(UTC)
        send.clicked_at = send.clicked_at or now
        send.opened_at = send.opened_at or now
        await db.commit()
    url = unquote(u)
    if not url.startswith(("http://", "https://")):
        url = "/"
    return RedirectResponse(url, 302)


@router.api_route("/e/u/{tok}", methods=["GET", "POST"])
async def unsubscribe(tok: str, db: AsyncSession = Depends(get_db)):
    contact = await db.scalar(select(Contact).where(Contact.unsubscribe_token == tok))
    if contact:
        contact.subscribed = False
        await db.commit()
    return HTMLResponse(
        "<!doctype html><meta name=viewport content='width=device-width'>"
        "<body style='font-family:system-ui;max-width:480px;margin:80px auto;text-align:center'>"
        "<h2>You're unsubscribed</h2><p>You won't receive further emails from this sender.</p></body>"
    )


async def _bio(db: AsyncSession, slug: str):
    brand = await db.scalar(select(Brand).where(Brand.slug == slug))
    if not brand:
        return None, None, None
    page = await db.scalar(select(BioPage).where(BioPage.brand_id == brand.id))
    if not page or not page.is_published:
        return brand, None, None
    avatar = await db.get(Media, page.avatar_media_id) if page.avatar_media_id else None
    return brand, page, avatar


@router.get("/b/{slug}")
async def bio_page(
    slug: str,
    request: Request,
    p: str | None = None,
    utm_source: str | None = None,
    utm_content: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    brand, page, avatar = await _bio(db, slug)
    if not page:
        return HTMLResponse("<h1>Page not found</h1>", 404)
    # the post the visitor came from, carried into the sign-up form
    target = await leads.target_from_marker(db, brand, p, utm_source, utm_content)
    page.views += 1
    await db.commit()
    return templates.TemplateResponse(
        request,
        "public/bio.html",
        {
            "brand": brand,
            "page": page,
            "avatar": avatar,
            "done": False,
            "marker": target.id if target else None,
        },
    )


@router.post("/b/{slug}/subscribe")
async def bio_subscribe(
    slug: str,
    request: Request,
    email: str = Form(...),
    name: str = Form(""),
    p: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    brand, page, avatar = await _bio(db, slug)
    if not page or not page.capture_email:
        return HTMLResponse("<h1>Not found</h1>", 404)
    clist = await db.get(ContactList, page.capture_list_id) if page.capture_list_id else None
    contact, _new = await leads.capture(
        db,
        brand,
        email,
        first=name,
        kind="bio",
        target=await leads.target_from_marker(db, brand, p),
        lists=[clist] if clist and clist.brand_id == brand.id else [],
    )
    if contact is not None:
        contact.subscribed = True
        await db.commit()
    return templates.TemplateResponse(
        request, "public/bio.html", {"brand": brand, "page": page, "avatar": avatar, "done": True}
    )
