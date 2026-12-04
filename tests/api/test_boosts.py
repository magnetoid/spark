"""Phase 6: boost a post. Sensitive, so off unless the install allows it (`allow_boost`) and a brand
owner turns it on. An editor or owner asks for a boost of a published Instagram or Facebook post;
money moves only after an owner approves it by typing the amount. Each boost has a lifetime
budget with an end date, within the brand's caps per boost and per month. Zernio's validateOnly
dry run goes first; the real boost goes out once, with an idempotency key, and is never retried
on its own. There is no MCP tool and no agent path for it."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from spark.config import get_settings
from spark.models import (
    ActivityLog,
    Boost,
    BrandMember,
    OutboundEvent,
    Post,
    PostStatus,
    PostTarget,
    SocialAccount,
    User,
)
from spark.models.core import Role
from spark.services import boosts, outbox
from tests.api.conftest import API

Z = "https://zernio.com/api/v1"
SETTINGS = {
    "enabled": True,
    "ad_account_id": "act_123",
    "currency": "USD",
    "max_per_boost": 100,
    "max_per_month": 250,
}


@pytest.fixture
async def ig(db, brand, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "zernio_api_key", "sk_test")
    monkeypatch.setattr(s, "zernio_base_url", Z)
    monkeypatch.setattr(s, "allow_boost", True)
    acc = SocialAccount(
        brand_id=brand.id,
        platform="instagram",
        provider="zernio",
        external_id="z-ig",
        handle="acme.ig",
    )
    acc.access_token = "tok"
    db.add(acc)
    await db.commit()
    return acc


async def _published(db, acc, text="Our oven turns 25", remote_id="zp-1") -> PostTarget:
    p = Post(brand_id=acc.brand_id, content=text, status=PostStatus.published)
    t = PostTarget(
        account_id=acc.id,
        status=PostStatus.published,
        published_at=datetime.now(UTC) - timedelta(days=1),
        remote_id=remote_id,
        remote_url=f"https://instagram.com/p/{remote_id}",
    )
    p.targets = [t]
    db.add(p)
    await db.commit()
    return t


async def _on(api, brand, **kw):
    r = await api.put(f"{API}/brands/{brand.id}/boosts/settings", json={**SETTINGS, **kw})
    assert r.status_code == 200, r.text
    return r.json()


async def _ask(api, brand, target, amount=50, **kw):
    return await api.post(
        f"{API}/brands/{brand.id}/boosts",
        json={"target_id": target.id, "amount": amount, "days": 7, "countries": ["US"], **kw},
    )


async def _as_editor(db, brand):
    user = await db.scalar(select(User))
    user.role = Role.editor
    db.add(BrandMember(brand_id=brand.id, user_id=user.id, role="editor"))
    await db.commit()


def _zernio_ok():
    validate = respx.post(f"{Z}/ads/boost", json__validateOnly=True).mock(
        return_value=httpx.Response(
            200, json={"validateOnly": True, "results": [{"node": "ad", "status": "validated"}]}
        )
    )
    create = respx.post(f"{Z}/ads/boost").mock(
        return_value=httpx.Response(
            201, json={"ad": {"_id": "ad-1", "status": "pending_review"}, "message": "ok"}
        )
    )
    return validate, create


# ---- the two switches and the caps -----------------------------------------------------------------
async def test_off_until_the_install_and_the_owner_say_so(api, db, brand, monkeypatch):
    r = await api.put(f"{API}/brands/{brand.id}/boosts/settings", json=SETTINGS)
    assert r.status_code == 403 and r.json()["code"] == "feature_off"
    assert (await api.get(f"{API}/session")).json()["features"]["boost"] is False

    monkeypatch.setattr(get_settings(), "allow_boost", True)
    data = await _on(api, brand)
    assert data["available"] and data["enabled"]
    assert data["settings"] == {
        "ad_account_id": "act_123",
        "currency": "USD",
        "max_per_boost": 100,
        "max_per_month": 250,
    }
    log = await db.scalar(select(ActivityLog).where(ActivityLog.object_type == "boost_settings"))
    assert log.verb == "turned on" and "USD 100 a boost, 250 a month" in log.summary

    # the brand's other settings never touch it
    await api.patch(f"{API}/brands/{brand.id}", json={"agent_config": {"never_say": ["x"]}})
    await db.refresh(brand)
    assert brand.agent_config["boost"]["max_per_month"] == 250
    assert brand.agent_config["sensitive"]["boost"] is True


async def test_only_owners_change_the_settings(api, db, brand, ig):
    await _as_editor(db, brand)
    r = await api.put(f"{API}/brands/{brand.id}/boosts/settings", json=SETTINGS)
    assert r.status_code == 403


async def test_asking_for_a_boost(api, db, brand, ig):
    t = await _published(db, ig)
    r = await _ask(api, brand, t)
    assert r.status_code == 403 and r.json()["code"] == "feature_off"  # the brand switch is off

    await _on(api, brand)
    r = await _ask(api, brand, t)
    assert r.status_code == 201, r.text
    b = r.json()
    assert (b["status"], b["amount"], b["currency"], b["days"]) == ("requested", 50, "USD", 7)
    assert b["handle"] == "acme.ig" and b["post_text"] == "Our oven turns 25"
    assert b["requested_by"] == "Owner" and b["goal"] == "engagement"
    ev = await db.scalar(select(OutboundEvent).where(OutboundEvent.event == "boost.requested"))
    assert ev.data["boost"]["amount"] == 50 and ev.data["boost"]["currency"] == "USD"


async def test_what_cannot_be_boosted(api, db, brand, ig):
    await _on(api, brand)
    dry = await db.scalar(select(SocialAccount).where(SocialAccount.platform == "dry_run"))
    on_dry = await _published(db, dry, remote_id="d-1")
    r = await _ask(api, brand, on_dry)
    assert r.status_code == 422 and "Instagram and Facebook" in r.json()["detail"]

    t = await _published(db, ig)
    r = await _ask(api, brand, t, amount=101)
    assert r.status_code == 422 and r.json()["code"] == "over_cap"
    assert "100" in r.json()["detail"]

    scheduled = await _published(db, ig, remote_id=None)
    scheduled.status = PostStatus.scheduled
    await db.commit()
    r = await _ask(api, brand, scheduled)
    assert r.status_code == 422 and r.json()["code"] == "not_published"


async def test_the_monthly_cap_counts_what_is_approved_or_running(api, db, brand, ig):
    await _on(api, brand)
    t = await _published(db, ig)
    for status in ("running", "ended", "approved", "rejected", "failed"):
        db.add(
            Boost(
                brand_id=brand.id,
                target_id=t.id,
                account_id=ig.id,
                amount=60,
                currency="USD",
                days=7,
                status=status,
            )
        )
    await db.commit()
    r = await _ask(api, brand, t, amount=71)  # 180 committed + 71 > 250
    assert r.status_code == 422 and r.json()["code"] == "over_cap"
    assert "70 left this month" in r.json()["detail"]
    assert (await _ask(api, brand, t, amount=70)).status_code == 201


# ---- approving: the only way money moves ----------------------------------------------------------
@respx.mock
async def test_an_owner_approves_by_typing_the_amount(api, db, brand, ig):
    validate, create = _zernio_ok()
    await _on(api, brand)
    t = await _published(db, ig)
    bid = (await _ask(api, brand, t)).json()["id"]
    url = f"{API}/brands/{brand.id}/boosts/{bid}/approve"

    r = await api.post(url, json={"confirm_amount": 5})
    assert r.status_code == 422 and r.json()["code"] == "confirm_mismatch"
    assert not validate.called and not create.called

    r = await api.post(url, json={"confirm_amount": 50})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "running" and b["approved_by"] == "Owner"
    assert validate.call_count == 1 and create.call_count == 1

    dry = json.loads(validate.calls.last.request.content)
    real = json.loads(create.calls.last.request.content)
    assert dry["validateOnly"] is True and "validateOnly" not in real
    assert real["accountId"] == "z-ig" and real["adAccountId"] == "act_123"
    assert real["postId"] == "zp-1" and real["goal"] == "engagement"
    assert (real["budgetAmount"], real["budgetType"], real["currency"]) == (50, "lifetime", "USD")
    assert real["targeting"] == {"countries": ["US"]}
    end = datetime.fromisoformat(real["endDate"]) - datetime.fromisoformat(real["startDate"])
    assert end == timedelta(days=7)
    assert create.calls.last.request.headers["Idempotency-Key"] == f"spark-boost-{bid}"

    row = await db.get(Boost, bid)
    await db.refresh(row)
    assert row.remote_id == "ad-1" and row.started_at is not None
    log = await db.scalar(
        select(ActivityLog).where(
            ActivityLog.object_type == "boost", ActivityLog.verb == "approved"
        )
    )
    assert "USD 50" in log.summary

    # approving twice does nothing more
    r = await api.post(url, json={"confirm_amount": 50})
    assert r.status_code == 409
    assert create.call_count == 1


@respx.mock
async def test_editors_ask_but_never_approve(api, db, brand, ig):
    _validate, create = _zernio_ok()
    await _on(api, brand)
    t = await _published(db, ig)
    await _as_editor(db, brand)
    bid = (await _ask(api, brand, t)).json()["id"]
    r = await api.post(f"{API}/brands/{brand.id}/boosts/{bid}/approve", json={"confirm_amount": 50})
    assert r.status_code == 403
    r = await api.post(f"{API}/brands/{brand.id}/boosts/{bid}/reject")
    assert r.status_code == 403
    assert not create.called


@respx.mock
async def test_a_failed_dry_run_spends_nothing(api, db, brand, ig):
    respx.post(f"{Z}/ads/boost").mock(
        return_value=httpx.Response(422, json={"error": "ad_account_payment_required"})
    )
    await _on(api, brand)
    t = await _published(db, ig)
    bid = (await _ask(api, brand, t)).json()["id"]
    r = await api.post(f"{API}/brands/{brand.id}/boosts/{bid}/approve", json={"confirm_amount": 50})
    assert r.status_code == 422 and r.json()["code"] == "boost_invalid"
    assert "ad_account_payment_required" in r.json()["detail"]
    row = await db.get(Boost, bid)
    await db.refresh(row)
    assert row.status == "requested" and "payment" in row.error  # fix it and approve again


@respx.mock
async def test_an_unconfirmed_boost_is_never_sent_again(api, db, brand, ig):
    respx.post(f"{Z}/ads/boost", json__validateOnly=True).mock(
        return_value=httpx.Response(200, json={"validateOnly": True, "results": []})
    )
    create = respx.post(f"{Z}/ads/boost").mock(return_value=httpx.Response(503, text="busy"))
    await _on(api, brand)
    t = await _published(db, ig)
    bid = (await _ask(api, brand, t)).json()["id"]
    r = await api.post(f"{API}/brands/{brand.id}/boosts/{bid}/approve", json={"confirm_amount": 50})
    assert r.status_code == 200
    b = r.json()
    assert b["status"] == "approved" and "check" in b["error"].lower()
    calls = create.call_count
    r = await api.post(f"{API}/brands/{brand.id}/boosts/{bid}/approve", json={"confirm_amount": 50})
    assert r.status_code == 409 and create.call_count == calls


async def test_reject(api, db, brand, ig):
    await _on(api, brand)
    t = await _published(db, ig)
    bid = (await _ask(api, brand, t)).json()["id"]
    r = await api.post(f"{API}/brands/{brand.id}/boosts/{bid}/reject")
    assert r.status_code == 200 and r.json()["status"] == "rejected"


# ---- stopping and results --------------------------------------------------------------------------
@respx.mock
async def test_stop_works_even_with_the_switches_off(api, db, brand, ig, monkeypatch):
    stop = respx.delete(f"{Z}/ads/ad-1").mock(
        return_value=httpx.Response(200, json={"message": "ok"})
    )
    t = await _published(db, ig)
    b = Boost(
        brand_id=brand.id,
        target_id=t.id,
        account_id=ig.id,
        amount=50,
        currency="USD",
        days=7,
        status="running",
        remote_id="ad-1",
    )
    db.add(b)
    await db.commit()
    monkeypatch.setattr(get_settings(), "allow_boost", False)
    await _as_editor(db, brand)  # stopping spend is never only the owner's
    r = await api.post(f"{API}/brands/{brand.id}/boosts/{b.id}/stop")
    assert r.status_code == 200 and r.json()["status"] == "ended"
    assert stop.called


@respx.mock
async def test_sync_reads_spend_and_results(db, brand, ig):
    t = await _published(db, ig)
    b = Boost(
        brand_id=brand.id,
        target_id=t.id,
        account_id=ig.id,
        amount=50,
        currency="USD",
        days=7,
        status="running",
        remote_id="ad-1",
    )
    done = Boost(
        brand_id=brand.id,
        target_id=t.id,
        account_id=ig.id,
        amount=20,
        currency="USD",
        days=3,
        status="running",
        remote_id="ad-2",
    )
    db.add_all([b, done])
    await db.commit()
    respx.get(f"{Z}/ads/ad-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "ad": {
                    "status": "active",
                    "metrics": {"spend": 12.5, "impressions": 4000, "reach": 3100, "clicks": 80},
                }
            },
        )
    )
    respx.get(f"{Z}/ads/ad-2").mock(
        return_value=httpx.Response(
            200,
            json={
                "ad": {
                    "status": "completed",
                    "metrics": {"spend": 20, "impressions": 9000, "clicks": 150},
                }
            },
        )
    )
    assert await boosts.sync(db) == 2
    await db.refresh(b)
    await db.refresh(done)
    assert (b.status, b.spend, b.impressions, b.reach, b.clicks) == (
        "running",
        12.5,
        4000,
        3100,
        80,
    )
    assert done.status == "ended" and done.ended_at is not None and done.reach is None


# ---- never from an agent ---------------------------------------------------------------------------
def test_the_chat_message_for_a_boost_request():
    data = {
        "boost": {"id": 4, "amount": 50, "currency": "USD", "days": 7},
        "post": {"text": "Our oven turns 25", "handle": "acme.ig"},
        "requested_by": "Dana",
    }
    text, link, label = outbox.describe("boost.requested", data, "Acme")
    assert text == (
        "[Acme] Dana asks to boost “Our oven turns 25” on acme.ig: USD 50 over 7 days. "
        "It needs an owner's approval."
    )
    assert link.endswith("/settings?tab=boosts") and label == "Open boosts"
    assert outbox.CHAT_SWITCH["boost.requested"] == "chat_on_approval"


def test_no_agent_can_boost():
    from spark import mcp_server
    from spark.services import janus_setup

    src = open(mcp_server.__file__).read()
    assert "boost" not in src.lower()
    assert not any("boost" in t for t in janus_setup.READ_TOOLS)
