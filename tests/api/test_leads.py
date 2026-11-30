"""Phase 5A: leads from posts. A contact can carry the post it came from (`source_target_id`)
and how it came in (`source_kind`): from the inbox ("Add to contacts" on a comment or message),
or from the bio page, which knows the post a visitor came from when the link in the post carries
the post marker. New leads send `lead.captured`; Analytics and reports count them."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from spark.config import get_settings
from spark.models import (
    Brand,
    Contact,
    InboxItem,
    Metric,
    OutboundEvent,
    Post,
    PostStatus,
    PostTarget,
    SocialAccount,
)
from spark.services import leads, outbox, reports
from spark.services.links import mark_for_target
from tests.api.conftest import API


async def _acc(db, brand) -> SocialAccount:
    return await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))


async def _published(db, acc, text="Autumn bread is here", remote_id="r-1", days_ago=2):
    at = datetime.now(UTC) - timedelta(days=days_ago)
    p = Post(brand_id=acc.brand_id, content=text, status=PostStatus.published)
    t = PostTarget(
        account_id=acc.id,
        status=PostStatus.published,
        published_at=at,
        remote_id=remote_id,
        remote_url=f"https://example.com/p/{remote_id}",
    )
    p.targets = [t]
    db.add(p)
    await db.flush()
    db.add(Metric(target_id=t.id, captured_at=at + timedelta(hours=6), impressions=500, likes=20))
    await db.commit()
    return t


async def _item(db, acc, *, kind="comment", thread="r-1", text="How do I order? me@dana.com"):
    it = InboxItem(
        brand_id=acc.brand_id,
        account_id=acc.id,
        kind=kind,
        external_id=f"c-{kind}-{thread}",
        thread_id=thread,
        author_name="Dana Kim",
        text=text,
        received_at=datetime.now(UTC),
    )
    db.add(it)
    await db.commit()
    return it


async def _events(db, name="lead.captured"):
    return (
        (await db.execute(select(OutboundEvent).where(OutboundEvent.event == name))).scalars().all()
    )


# ---- inbox -----------------------------------------------------------------------------------------
async def test_add_a_commenter_to_contacts(api, db, brand):
    acc = await _acc(db, brand)
    t = await _published(db, acc)
    it = await _item(db, acc)
    r = await api.post(
        f"{API}/brands/{brand.id}/inbox/items/{it.id}/contact",
        json={"email": "Me@Dana.com", "first_name": "Dana", "last_name": "Kim"},
    )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["created"] is True
    c = out["contact"]
    assert c["email"] == "me@dana.com" and c["first_name"] == "Dana"
    assert c["source"] == "inbox" and c["source_kind"] == "comment"
    assert c["source_post"] == {
        "post_id": t.post_id,
        "target_id": t.id,
        "handle": "acme",
        "platform": "dry_run",
        "text": "Autumn bread is here",
        "url": "https://example.com/p/r-1",
    }

    [ev] = await _events(db)
    assert ev.brand_id == brand.id
    assert ev.data["contact"] == {"id": c["id"], "email": "me@dana.com", "name": "Dana Kim"}
    assert ev.data["source"] == "comment" and ev.data["post"]["post_id"] == t.post_id

    # the same person again: nothing new, the first source stays
    it2 = await _item(db, acc, kind="dm", thread="dm-9")
    r = await api.post(
        f"{API}/brands/{brand.id}/inbox/items/{it2.id}/contact", json={"email": "me@dana.com"}
    )
    assert r.status_code == 200 and r.json()["created"] is False
    assert r.json()["contact"]["source_kind"] == "comment"
    assert len(await _events(db)) == 1


async def test_a_message_not_tied_to_a_post(api, db, brand):
    acc = await _acc(db, brand)
    it = await _item(db, acc, kind="dm", thread="dm-1")
    r = await api.post(
        f"{API}/brands/{brand.id}/inbox/items/{it.id}/contact", json={"email": "x@y.co"}
    )
    c = r.json()["contact"]
    assert c["source_kind"] == "dm" and c["source_post"] is None


async def test_add_to_contacts_checks_the_email_and_the_brand(api, db, brand):
    acc = await _acc(db, brand)
    it = await _item(db, acc)
    r = await api.post(
        f"{API}/brands/{brand.id}/inbox/items/{it.id}/contact", json={"email": "not an email"}
    )
    assert r.status_code == 422
    other = Brand(name="Other", slug="other", timezone="UTC")
    db.add(other)
    await db.commit()
    r = await api.post(
        f"{API}/brands/{other.id}/inbox/items/{it.id}/contact", json={"email": "a@b.co"}
    )
    assert r.status_code in (403, 404)


# ---- the bio page ----------------------------------------------------------------------------------
def test_published_posts_mark_links_to_the_bio_page():
    base = get_settings().base_url.rstrip("/")
    text = f"Join us: {base}/b/acme and {base}/b/acme?x=1 or {base}/b/acmes/more"
    assert mark_for_target(text, 42) == (
        f"Join us: {base}/b/acme?p=42 and {base}/b/acme?x=1&p=42 or {base}/b/acmes/more"
    )


async def test_the_bio_form_remembers_the_post(api, db, brand):
    acc = await _acc(db, brand)
    t = await _published(db, acc)
    await api.get(f"{API}/brands/{brand.id}/bio")  # creates the page
    r = await api.get(f"/b/acme?p={t.id}")
    assert f'name="p" value="{t.id}"' in r.text
    r = await api.post("/b/acme/subscribe", data={"email": "fan@example.com", "p": str(t.id)})
    assert r.status_code == 200 and "on the list" in r.text
    c = await db.scalar(select(Contact).where(Contact.email == "fan@example.com"))
    assert (c.source, c.source_kind, c.source_target_id) == ("bio", "bio", t.id)
    [ev] = await _events(db)
    assert ev.data["source"] == "bio" and ev.data["post"]["target_id"] == t.id


async def test_a_short_link_to_the_bio_page_also_counts(api, db, brand):
    """A Spark short link adds utm_source=<platform> and utm_content=post-<id> on the way."""
    acc = await _acc(db, brand)
    t = await _published(db, acc)
    await api.get(f"{API}/brands/{brand.id}/bio")
    r = await api.get(f"/b/acme?utm_source=dry_run&utm_content=post-{t.post_id}")
    assert f'name="p" value="{t.id}"' in r.text


async def test_the_bio_form_ignores_a_post_of_another_brand(api, db, brand):
    other = Brand(name="Other", slug="other", timezone="UTC")
    db.add(other)
    await db.flush()
    oacc = SocialAccount(brand_id=other.id, platform="dry_run", external_id="o", handle="o")
    oacc.access_token = "tok"
    db.add(oacc)
    await db.commit()
    t = await _published(db, oacc)
    await api.get(f"{API}/brands/{brand.id}/bio")
    await api.post("/b/acme/subscribe", data={"email": "fan@example.com", "p": str(t.id)})
    await api.post("/b/acme/subscribe", data={"email": "two@example.com", "p": "nope"})
    for email in ("fan@example.com", "two@example.com"):
        c = await db.scalar(select(Contact).where(Contact.email == email))
        assert c.source_kind == "bio" and c.source_target_id is None


async def test_an_existing_contact_keeps_its_first_source(api, db, brand):
    acc = await _acc(db, brand)
    t = await _published(db, acc)
    await api.post(f"{API}/brands/{brand.id}/contacts", json={"email": "old@example.com"})
    await api.get(f"{API}/brands/{brand.id}/bio")
    await api.post("/b/acme/subscribe", data={"email": "old@example.com", "p": str(t.id)})
    c = await db.scalar(select(Contact).where(Contact.email == "old@example.com"))
    assert c.source_kind is None and c.source_target_id is None
    assert await _events(db) == []


# ---- chat ------------------------------------------------------------------------------------------
def test_the_chat_message_for_a_lead():
    data = {
        "contact": {"id": 1, "email": "me@dana.com", "name": "Dana Kim"},
        "source": "bio",
        "post": {"post_id": 7, "handle": "acme", "platform": "instagram", "text": "Autumn bread"},
    }
    text, link, label = outbox.describe("lead.captured", data, "Acme")
    assert (
        text
        == "[Acme] New lead: Dana Kim (me@dana.com), from the bio page, via “Autumn bread” on acme."
    )
    assert link.endswith("/audience") and label == "Open contacts"
    assert outbox.CHAT_SWITCH["lead.captured"] == "chat_on_lead"
    data = {"contact": {"id": 1, "email": "x@y.co", "name": ""}, "source": "dm", "post": None}
    assert outbox.describe("lead.captured", data, "")[0] == "New lead: x@y.co, from a message."


# ---- numbers ---------------------------------------------------------------------------------------
async def test_analytics_count_leads_per_post(api, db, brand):
    acc = await _acc(db, brand)
    t = await _published(db, acc)
    for n in range(2):
        await leads.capture(db, brand, f"l{n}@example.com", kind="bio", target=t)
    await leads.capture(db, brand, "solo@example.com", kind="bio", target=None)
    await db.commit()
    await api.post(f"{API}/brands/{brand.id}/contacts", json={"email": "manual@example.com"})
    data = (await api.get(f"{API}/brands/{brand.id}/analytics?days=30")).json()
    assert data["leads"] == 3  # people who came from social, not typed in or imported
    [top] = data["top"]
    assert top["leads"] == 2

    today = date.today()
    rep = await reports.build(db, brand, today - timedelta(days=6), today)
    assert rep["totals"]["leads"] == 3
    assert rep["compare"]["leads"]["current"] == 3
    assert rep["top_posts"][0]["leads"] == 2
