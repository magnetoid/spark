"""Phase 5B: comment-to-message replies. Sensitive, so off unless two switches are on: the
install's `allow_comment_dm` and the brand's own switch (owner only). An automation watches one
Instagram or Facebook channel for comments with a keyword and answers each with one private
message, through Zernio's private reply. Spark sends them itself, so every limit is checked
before each message: one per comment, comments under 7 days old that came in while it was on,
one message per person a day, a daily cap per channel that pauses it, and the brand's
guardrails. Each message leaves an activity log entry."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from spark.config import get_settings
from spark.models import (
    ActivityLog,
    AutomationSend,
    BrandMember,
    CommentAutomation,
    InboxItem,
    OutboundEvent,
    SocialAccount,
    User,
)
from spark.models.core import Role
from spark.services import comment_dm, gates, outbox
from tests.api.conftest import API

Z = "https://zernio.com/api/v1"
NOW = datetime(2026, 12, 2, 12, tzinfo=UTC)


@pytest.fixture
async def ig(db, brand, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "zernio_api_key", "sk_test")
    monkeypatch.setattr(s, "zernio_base_url", Z)
    monkeypatch.setattr(s, "allow_comment_dm", True)
    acc = SocialAccount(
        brand_id=brand.id,
        platform="instagram",
        provider="zernio",
        external_id="z-ig",
        handle="acme.ig",
    )
    acc.access_token = "tok"
    db.add(acc)
    brand.agent_config = {"never_say": ["cheap"], "sensitive": {"comment_dm": True}}
    await db.commit()
    return acc


async def _auto(
    db,
    acc,
    *,
    keywords=("guide",),
    message="Hi {name}! Here it is: https://acme.test/guide",
    since=NOW - timedelta(days=1),
    **kw,
) -> CommentAutomation:
    a = CommentAutomation(
        brand_id=acc.brand_id,
        account_id=acc.id,
        name="Guide",
        keywords=list(keywords),
        match_mode=kw.pop("match_mode", "word"),
        message=message,
        enabled=True,
        active_since=since,
        **kw,
    )
    db.add(a)
    await db.commit()
    return a


_n = 0


async def _comment(
    db,
    acc,
    text="Send me the GUIDE please",
    *,
    who="u1",
    name="Dana Kim",
    at=NOW - timedelta(minutes=5),
    direction="incoming",
) -> InboxItem:
    global _n
    _n += 1
    it = InboxItem(
        brand_id=acc.brand_id,
        account_id=acc.id,
        kind="comment",
        external_id=f"c{_n}",
        thread_id="m-1",
        direction=direction,
        author_external_id=who,
        author_name=name,
        text=text,
        received_at=at,
    )
    db.add(it)
    await db.commit()
    return it


async def _sends(db):
    return (await db.execute(select(AutomationSend).order_by(AutomationSend.id))).scalars().all()


def _ok(route):
    route.mock(
        return_value=httpx.Response(
            200, json={"status": "success", "messageId": "mid-1", "platform": "instagram"}
        )
    )


# ---- the two switches -------------------------------------------------------------------------------
async def test_both_switches_must_be_on(db, brand, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "allow_comment_dm", False)
    brand.agent_config = {"sensitive": {"comment_dm": True}}
    assert gates.allowed(brand, "comment_dm") is False
    monkeypatch.setattr(s, "allow_comment_dm", True)
    assert gates.allowed(brand, "comment_dm") is True
    brand.agent_config = {"sensitive": {"comment_dm": False}}
    assert gates.allowed(brand, "comment_dm") is False
    brand.agent_config = {}
    assert gates.allowed(brand, "comment_dm") is False


async def test_the_brand_switch_is_the_owners_and_is_logged(api, db, brand, monkeypatch):
    r = await api.put(f"{API}/brands/{brand.id}/automations/switch", json={"enabled": True})
    assert r.status_code == 403 and r.json()["code"] == "feature_off"  # the install says no

    monkeypatch.setattr(get_settings(), "allow_comment_dm", True)
    r = await api.put(f"{API}/brands/{brand.id}/automations/switch", json={"enabled": True})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True and r.json()["available"] is True
    await db.refresh(brand)
    assert brand.agent_config["sensitive"] == {"comment_dm": True}
    log = await db.scalar(select(ActivityLog).where(ActivityLog.object_type == "comment_dm"))
    assert log.verb == "turned on" and log.actor_name == "Owner"

    # saving the brand's other settings neither turns it on nor off
    r = await api.patch(
        f"{API}/brands/{brand.id}", json={"agent_config": {"never_say": ["x"], "sensitive": {}}}
    )
    assert r.status_code == 200
    await db.refresh(brand)
    assert brand.agent_config["sensitive"] == {"comment_dm": True}
    assert brand.agent_config["never_say"] == ["x"]

    user = await db.scalar(select(User))
    user.role = Role.editor
    db.add(BrandMember(brand_id=brand.id, user_id=user.id, role="editor"))
    await db.commit()
    r = await api.put(f"{API}/brands/{brand.id}/automations/switch", json={"enabled": False})
    assert r.status_code == 403
    assert (await api.get(f"{API}/brands/{brand.id}/automations")).status_code == 403


async def test_session_says_whether_the_install_allows_it(api, monkeypatch):
    assert (await api.get(f"{API}/session")).json()["features"]["comment_dm"] is False
    monkeypatch.setattr(get_settings(), "allow_comment_dm", True)
    assert (await api.get(f"{API}/session")).json()["features"]["comment_dm"] is True


# ---- setting one up --------------------------------------------------------------------------------
async def test_create_an_automation(api, db, brand, ig):
    body = {
        "account_id": ig.id,
        "name": "Free guide",
        "keywords": ["guide", " "],
        "match_mode": "word",
        "message": "Hi {name}, here is the guide: https://acme.test/guide",
    }
    r = await api.post(f"{API}/brands/{brand.id}/automations", json=body)
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["keywords"] == ["guide"] and a["enabled"] is True and a["handle"] == "acme.ig"
    assert a["sent_today"] == 0 and a["paused_reason"] is None
    row = await db.get(CommentAutomation, a["id"])
    assert row.active_since is not None

    data = (await api.get(f"{API}/brands/{brand.id}/automations")).json()
    assert data["available"] and data["enabled"] and data["daily_cap"] == 100
    assert [x["name"] for x in data["automations"]] == ["Free guide"]


async def test_what_an_automation_may_not_be(api, db, brand, ig):
    dry = await db.scalar(select(SocialAccount).where(SocialAccount.platform == "dry_run"))
    base = {"account_id": ig.id, "name": "G", "keywords": ["guide"], "message": "Here it is"}
    url = f"{API}/brands/{brand.id}/automations"
    r = await api.post(url, json={**base, "account_id": dry.id})
    assert r.status_code == 422 and "Instagram and Facebook" in r.json()["detail"]
    r = await api.post(url, json={**base, "keywords": []})
    assert r.status_code == 422
    r = await api.post(url, json={**base, "message": "So cheap!"})
    assert r.status_code == 422 and "cheap" in r.json()["detail"]

    brand.agent_config = {"sensitive": {"comment_dm": False}}
    await db.commit()
    r = await api.post(url, json=base)
    assert r.status_code == 403 and r.json()["code"] == "feature_off"


async def test_turning_it_back_on_starts_from_now(api, db, brand, ig):
    a = await _auto(db, ig, paused_reason="daily_cap")
    a.enabled = False
    await db.commit()
    r = await api.patch(f"{API}/brands/{brand.id}/automations/{a.id}", json={"enabled": True})
    assert r.status_code == 200 and r.json()["paused_reason"] is None
    await db.refresh(a)
    since = a.active_since.replace(tzinfo=a.active_since.tzinfo or UTC)
    assert since > datetime.now(UTC) - timedelta(minutes=1)  # comments from while it was off: no
    r = await api.delete(f"{API}/brands/{brand.id}/automations/{a.id}")
    assert r.status_code == 204
    assert await db.scalar(select(CommentAutomation.id).where(CommentAutomation.id == a.id)) is None


# ---- sending ----------------------------------------------------------------------------------------
@respx.mock
async def test_a_matching_comment_gets_one_private_message(db, brand, ig):
    route = respx.post(f"{Z}/inbox/comments/m-1/c{_n + 1}/private-reply")
    _ok(route)
    a = await _auto(db, ig)
    it = await _comment(db, ig)
    assert await comment_dm.run(db, now=NOW) == {"sent": 1, "skipped": 0, "failed": 0}
    sent = route.calls.last.request
    import json

    assert json.loads(sent.content) == {
        "accountId": "z-ig",
        "message": "Hi Dana! Here it is: https://acme.test/guide",
    }
    [s] = await _sends(db)
    assert (s.status, s.inbox_item_id, s.automation_id, s.person) == ("sent", it.id, a.id, "u1")
    log = await db.scalar(select(ActivityLog).where(ActivityLog.object_type == "inbox_item"))
    assert log.verb == "sent a comment message to" and log.actor_name == "Spark"

    # never twice for the same comment
    assert await comment_dm.run(db, now=NOW + timedelta(minutes=1)) == {
        "sent": 0,
        "skipped": 0,
        "failed": 0,
    }
    assert route.call_count == 1


@respx.mock
async def test_comments_that_get_nothing(db, brand, ig):
    route = respx.post(url__regex=rf"{Z}/inbox/comments/.*/private-reply")
    _ok(route)
    await _auto(db, ig, since=NOW - timedelta(hours=2))
    await _comment(db, ig, "guidelines?")  # whole word only
    await _comment(db, ig, "guide", at=NOW - timedelta(hours=3))  # before it was turned on
    await _comment(db, ig, "guide", direction="outgoing")  # the brand's own
    old = await _auto(db, ig, since=NOW - timedelta(days=30))
    old.keywords = ["price"]
    await db.commit()
    await _comment(db, ig, "price?", at=NOW - timedelta(days=8))  # Meta allows 7 days
    assert await comment_dm.run(db, now=NOW) == {"sent": 0, "skipped": 0, "failed": 0}
    assert route.call_count == 0


@respx.mock
async def test_one_message_per_person_a_day(db, brand, ig):
    route = respx.post(url__regex=rf"{Z}/inbox/comments/.*/private-reply")
    _ok(route)
    await _auto(db, ig)
    await _comment(db, ig, "guide", who="u1")
    await _comment(db, ig, "GUIDE again", who="u1")
    await _comment(db, ig, "guide", who="u2")
    assert await comment_dm.run(db, now=NOW) == {"sent": 2, "skipped": 1, "failed": 0}
    assert [(s.person, s.status, s.reason) for s in await _sends(db)] == [
        ("u1", "sent", None),
        ("u1", "skipped", "cooldown"),
        ("u2", "sent", None),
    ]


@respx.mock
async def test_the_daily_cap_pauses_and_alerts(db, brand, ig, monkeypatch):
    monkeypatch.setattr(get_settings(), "comment_dm_daily_cap", 2)
    route = respx.post(url__regex=rf"{Z}/inbox/comments/.*/private-reply")
    _ok(route)
    a = await _auto(db, ig)
    for who in ("u1", "u2", "u3"):
        await _comment(db, ig, "guide", who=who)
    assert await comment_dm.run(db, now=NOW) == {"sent": 2, "skipped": 0, "failed": 0}
    await db.refresh(a)
    assert a.enabled is False and a.paused_reason == "daily_cap"
    ev = await db.scalar(select(OutboundEvent).where(OutboundEvent.event == "automation.paused"))
    assert ev.data["automation"] == {"id": a.id, "name": "Guide"}
    assert ev.data["reason"] == "daily_cap" and ev.data["channel"]["handle"] == "acme.ig"
    assert route.call_count == 2


@respx.mock
async def test_guardrails_hold_a_message_written_before_them(db, brand, ig):
    route = respx.post(url__regex=rf"{Z}/inbox/comments/.*/private-reply")
    _ok(route)
    a = await _auto(db, ig, message="Cheap guide here")
    await _comment(db, ig, "guide")
    assert await comment_dm.run(db, now=NOW) == {"sent": 0, "skipped": 0, "failed": 0}
    await db.refresh(a)
    assert a.enabled is False and a.paused_reason == "guardrails"
    assert route.call_count == 0


@respx.mock
async def test_what_zernio_says_no_to(db, brand, ig):
    a = await _auto(db, ig)
    used = await _comment(db, ig, "guide", who="u1")
    limited = await _comment(db, ig, "guide", who="u2")
    respx.post(f"{Z}/inbox/comments/m-1/{used.external_id}/private-reply").mock(
        return_value=httpx.Response(
            400, json={"error": "consumed", "details": {"privateReplyConsumed": True}}
        )
    )
    slow = respx.post(f"{Z}/inbox/comments/m-1/{limited.external_id}/private-reply")
    slow.mock(return_value=httpx.Response(429, json={"error": "rate limited"}))
    assert await comment_dm.run(db, now=NOW) == {"sent": 0, "skipped": 0, "failed": 1}
    [s] = await _sends(db)
    assert s.inbox_item_id == used.id and s.status == "failed"  # never tried again

    # a rate limit leaves the comment for the next run; an unknown outcome is never retried
    slow.mock(
        return_value=httpx.Response(502, json={"details": {"privateReplyOutcome": "unknown"}})
    )
    assert await comment_dm.run(db, now=NOW + timedelta(minutes=1)) == {
        "sent": 0,
        "skipped": 0,
        "failed": 1,
    }
    assert [x.status for x in await _sends(db)] == ["failed", "unknown"]
    await db.refresh(a)
    assert a.enabled is True


@respx.mock
async def test_either_switch_off_stops_everything(db, brand, ig, monkeypatch):
    route = respx.post(url__regex=rf"{Z}/inbox/comments/.*/private-reply")
    _ok(route)
    await _auto(db, ig)
    await _comment(db, ig, "guide")
    monkeypatch.setattr(get_settings(), "allow_comment_dm", False)
    assert (await comment_dm.run(db, now=NOW))["sent"] == 0
    monkeypatch.setattr(get_settings(), "allow_comment_dm", True)
    brand.agent_config = {"sensitive": {"comment_dm": False}}
    await db.commit()
    assert (await comment_dm.run(db, now=NOW))["sent"] == 0
    assert route.call_count == 0


@respx.mock
async def test_the_page_lists_what_went_out(api, db, brand, ig):
    _ok(respx.post(url__regex=rf"{Z}/inbox/comments/.*/private-reply"))
    a = await _auto(db, ig, since=datetime.now(UTC) - timedelta(hours=1))
    await _comment(db, ig, "guide", at=datetime.now(UTC) - timedelta(minutes=5))
    await comment_dm.run(db)
    data = (await api.get(f"{API}/brands/{brand.id}/automations")).json()
    [row] = data["automations"]
    assert row["id"] == a.id and row["sent_today"] == 1 and row["sent_total"] == 1
    [s] = data["recent"]
    assert s["status"] == "sent" and s["author"] == "Dana Kim" and s["automation"] == "Guide"
    assert s["comment"] == "guide" and s["handle"] == "acme.ig"


def test_the_chat_message_when_one_pauses():
    data = {
        "automation": {"id": 3, "name": "Guide"},
        "channel": {"handle": "acme.ig", "platform": "instagram"},
        "reason": "daily_cap",
        "cap": 100,
    }
    text, link, label = outbox.describe("automation.paused", data, "Acme")
    assert text == (
        "[Acme] Comment messages “Guide” on acme.ig paused: it reached the daily limit of 100 "
        "messages. Turn it back on when you are ready."
    )
    assert link.endswith("/settings?tab=inbox") and label == "Open comment messages"
    assert outbox.CHAT_SWITCH["automation.paused"] == "chat_on_automation"


async def test_comments_from_while_the_brand_switch_was_off_get_nothing(api, db, brand, ig):
    a = await _auto(db, ig, since=datetime.now(UTC) - timedelta(days=2))
    r = await api.put(f"{API}/brands/{brand.id}/automations/switch", json={"enabled": False})
    assert r.json()["enabled"] is False
    r = await api.put(f"{API}/brands/{brand.id}/automations/switch", json={"enabled": True})
    assert r.json()["enabled"] is True
    await db.refresh(a)
    since = a.active_since.replace(tzinfo=a.active_since.tzinfo or UTC)
    assert since > datetime.now(UTC) - timedelta(minutes=1)


async def test_comments_from_while_the_install_said_no_get_nothing(db, brand, ig, monkeypatch):
    a = await _auto(db, ig, since=NOW - timedelta(days=2))
    monkeypatch.setattr(get_settings(), "allow_comment_dm", False)
    await comment_dm.run(db, now=NOW)
    await db.refresh(a)
    assert a.active_since.replace(tzinfo=a.active_since.tzinfo or UTC) == NOW
