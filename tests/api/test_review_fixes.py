"""Fixes from a review of the newest features: client connect links, goal alerts, evergreen,
winners, follower goals and the address check for fetched URLs."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import respx
from sqlalchemy import select

from spark.models import Brand, Metric, Post, PostStatus, PostTarget, SocialAccount
from spark.services import ai as ai_svc
from spark.services import evergreen, fetch, follower_goals, goals, notify
from spark.services.email import ConsoleSender
from tests.api.conftest import API
from tests.api.test_client_work import Z, _link, _token, zkey  # noqa: F401

MON = datetime(2026, 11, 16, 9, tzinfo=UTC)
THU = MON + timedelta(days=3, hours=1)


def _z(_id: str, platform: str, name: str) -> dict:
    return {"_id": _id, "platform": platform, "username": name, "profileId": "prof-acme"}


async def _start(api, anon, db, brand, platform="linkedin", **link_body) -> tuple[str, str]:
    """Open a connect link for `platform`; returns (token, state)."""
    brand.zernio_profile_id = "prof-acme"
    await db.commit()
    token = _token(await _link(api, brand, **link_body))
    connect = respx.get(f"{Z}/connect/{platform}").mock(
        return_value=httpx.Response(200, json={"authUrl": "https://net.example/auth"})
    )
    r = await anon.get(f"/c/{token}/go/{platform}")
    assert r.status_code == 303, r.text
    redirect = urlparse(connect.calls.last.request.url.params["redirect_url"])
    return token, parse_qs(redirect.query)["state"][0]


async def _handles(db, brand) -> dict[str, bool]:
    rows = await db.execute(
        select(SocialAccount)
        .where(SocialAccount.brand_id == brand.id, SocialAccount.provider == "zernio")
        .execution_options(populate_existing=True)  # the route changed them in its own session
    )
    return {a.handle: a.is_active for a in rows.scalars()}


# ---- client connect links ---------------------------------------------------------------------
@respx.mock
async def test_client_callback_saves_only_the_network_it_connected(api, anon, db, brand, zkey):  # noqa: F811
    token, state = await _start(api, anon, db, brand, platforms=["linkedin"])
    respx.get(f"{Z}/accounts").mock(
        return_value=httpx.Response(
            200,
            json={"accounts": [_z("z-li", "linkedin", "acme-co"), _z("z-tt", "tiktok", "acme-tt")]},
        )
    )
    r = await anon.get("/accounts/zernio/client-callback", params={"state": state})
    assert r.status_code == 303 and "connected=" in r.headers["location"]
    assert await _handles(db, brand) == {"acme-co": True}  # not the TikTok in the same profile


@respx.mock
async def test_client_callback_refuses_an_account_of_another_network(api, anon, db, brand, zkey):  # noqa: F811
    token, state = await _start(api, anon, db, brand, platforms=["linkedin"])
    respx.get(f"{Z}/accounts").mock(
        return_value=httpx.Response(
            200,
            json={"accounts": [_z("z-li", "linkedin", "acme-co"), _z("z-tt", "tiktok", "acme-tt")]},
        )
    )
    r = await anon.get(
        "/accounts/zernio/client-callback", params={"state": state, "accountId": "z-tt"}
    )
    assert r.status_code == 303 and "error=" in r.headers["location"]
    assert await _handles(db, brand) == {}


@respx.mock
async def test_client_callback_leaves_switched_off_channels_off(api, anon, db, brand, zkey):  # noqa: F811
    old = SocialAccount(
        brand_id=brand.id,
        platform="linkedin",
        provider="zernio",
        external_id="z-old",
        handle="acme-old",
        is_active=False,
    )
    old.access_token = "tok"
    db.add(old)
    await db.commit()
    token, state = await _start(api, anon, db, brand)
    respx.get(f"{Z}/accounts").mock(
        return_value=httpx.Response(
            200,
            json={
                "accounts": [
                    _z("z-old", "linkedin", "acme-old"),
                    _z("z-new", "linkedin", "acme-new"),
                ]
            },
        )
    )
    r = await anon.get("/accounts/zernio/client-callback", params={"state": state})
    assert r.status_code == 303 and "connected=" in r.headers["location"]
    assert await _handles(db, brand) == {"acme-old": False, "acme-new": True}


@respx.mock
async def test_client_page_messages_are_codes_not_free_text(api, anon, db, brand, zkey):  # noqa: F811
    """The public page shows its own wording for a code, so a crafted link cannot put words on it."""
    token = _token(await _link(api, brand, platforms=["linkedin"]))
    r = await anon.get(f"/c/{token}/go/tiktok")
    assert r.status_code == 303
    assert r.headers["location"] == f"/c/{token}?error=wrong_network"


# ---- fetched URLs -------------------------------------------------------------------------------
def test_shared_and_carrier_addresses_are_not_public():
    assert fetch._public_ip("8.8.8.8") is True
    assert fetch._public_ip("100.64.0.1") is False  # carrier-grade NAT, also Tailscale
    assert fetch._public_ip("100.100.100.200") is False  # a cloud metadata address
    assert fetch._public_ip("192.0.2.10") is False  # documentation range
    assert fetch._public_ip("2606:4700:4700::1111") is True


# ---- goal alerts ----------------------------------------------------------------------------------
async def test_one_brand_failing_does_not_repeat_another_brands_goal_alert(db, brand, monkeypatch):
    ConsoleSender.sent.clear()
    acc = await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))
    acc.posting_goal, acc.posting_goal_since = 3, MON - timedelta(weeks=1)
    b2 = Brand(name="Second", slug="second", timezone="UTC")
    db.add(b2)
    await db.flush()
    a2 = SocialAccount(brand_id=b2.id, platform="dry_run", external_id="dry-2", handle="second")
    a2.access_token = "tok"
    a2.posting_goal, a2.posting_goal_since = 3, MON - timedelta(weeks=1)
    db.add(a2)
    await db.commit()
    real = notify.layout

    def layout(title, *a, **kw):
        if title.startswith("Second"):
            raise RuntimeError("template broke")
        return real(title, *a, **kw)

    monkeypatch.setattr(notify, "layout", layout)
    sender = ConsoleSender()
    assert await goals.alert_gaps(db, sender, THU) == 1  # the first brand, despite the second
    assert await goals.alert_gaps(db, sender, THU + timedelta(hours=1)) == 0  # and only once
    assert len(ConsoleSender.sent) == 1


# ---- evergreen ------------------------------------------------------------------------------------
async def _evergreen(db, brand, accounts, **kw) -> Post:
    long_ago = datetime.now(UTC) - timedelta(days=40)
    p = Post(
        brand_id=brand.id,
        content="Our story",
        status=PostStatus.published,
        scheduled_at=long_ago,
        evergreen=True,
        recycle_every_days=30,
        **kw,
    )
    p.targets = [
        PostTarget(
            account_id=a.id,
            status=PostStatus.published,
            scheduled_at=long_ago,
            published_at=long_ago,
        )
        for a in accounts
    ]
    db.add(p)
    await db.commit()
    return p


async def _second_channel(db, brand, active=True) -> SocialAccount:
    a = SocialAccount(
        brand_id=brand.id, platform="dry_run", external_id="dry-b", handle="b", is_active=active
    )
    a.access_token = "tok"
    db.add(a)
    await db.commit()
    return a


async def test_evergreen_copy_leaves_out_channels_switched_off(db, brand):
    acc = await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))
    off = await _second_channel(db, brand, active=False)
    p = await _evergreen(db, brand, [acc, off])
    assert await evergreen.recycle(db) == 1
    copy = await db.scalar(select(Post).where(Post.recycled_from_id == p.id))
    await db.refresh(copy, ["targets"])
    assert [t.account_id for t in copy.targets] == [acc.id]


async def test_evergreen_with_no_active_channel_makes_no_copy(db, brand):
    off = await _second_channel(db, brand, active=False)
    await _evergreen(db, brand, [off])
    assert await evergreen.recycle(db) == 0


async def test_an_ai_crash_keeps_the_text_instead_of_stopping_the_run(db, brand, monkeypatch):
    class Broken:
        async def rewrite(self, *a, **kw):
            raise RuntimeError("socket closed")

    monkeypatch.setattr(ai_svc, "ContentAI", lambda **kw: Broken())
    acc = await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))
    p = await _evergreen(db, brand, [acc], evergreen_rewrite=True)
    assert await evergreen.recycle(db) == 1
    copy = await db.scalar(select(Post).where(Post.recycled_from_id == p.id))
    assert copy.content == "Our story" and copy.status == PostStatus.scheduled


# ---- winners --------------------------------------------------------------------------------------
async def test_sharing_a_winner_twice_does_not_make_a_second_draft(api, db, brand):
    acc = await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))
    two = await _second_channel(db, brand)
    at = datetime.now(UTC) - timedelta(days=2)
    p = Post(brand_id=brand.id, content="Big hit", status=PostStatus.published)
    t = PostTarget(account_id=acc.id, status=PostStatus.published, published_at=at)
    p.targets = [t]
    db.add(p)
    await db.flush()
    db.add(Metric(target_id=t.id, captured_at=at, impressions=1000, likes=60))
    await db.commit()
    url = f"{API}/brands/{brand.id}/winners/{t.id}/share"
    assert (await api.post(url, json={"account_ids": [two.id]})).status_code == 200
    r = await api.post(url, json={"account_ids": [two.id]})
    assert r.status_code == 422 and r.json()["code"] == "unknown_channel"
    drafts = await db.execute(select(Post).where(Post.source == "winner_share"))
    assert len(drafts.scalars().all()) == 1


# ---- follower goals -------------------------------------------------------------------------------
async def test_a_goal_whose_date_passed_does_not_block_saving_others(api, db, brand):
    acc = await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))
    two = await _second_channel(db, brand)
    passed = datetime.now(UTC).date() - timedelta(days=3)
    acc.follower_goal, acc.follower_goal_by = 5000, passed
    await db.commit()
    url = f"{API}/brands/{brand.id}/follower-goals"
    r = await api.put(
        url,
        json={
            "goals": [
                {"account_id": acc.id, "target": 5000, "by": passed.isoformat()},  # unchanged
                {"account_id": two.id, "target": 900, "by": None},
            ]
        },
    )
    assert r.status_code == 200, r.text
    await db.refresh(two)
    assert two.follower_goal == 900
    # a new date in the past is still refused
    r = await api.put(
        url, json={"goals": [{"account_id": two.id, "target": 900, "by": passed.isoformat()}]}
    )
    assert r.status_code == 422 and r.json()["code"] == "date_in_past"


def test_today_follows_the_brands_timezone():
    late = datetime(2026, 11, 28, 23, 30, tzinfo=UTC)
    assert follower_goals.local_today("Asia/Tokyo", late).isoformat() == "2026-11-29"
    assert follower_goals.local_today("America/New_York", late).isoformat() == "2026-11-28"
