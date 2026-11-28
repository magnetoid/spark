"""Phase 4: evergreen posts that come back from a new angle, and an end date for evergreen posts.

With "rewrite" on, the AI writes the post again each time and the copy waits as a draft with a
suggested time, because nobody has read the new text yet. Without an AI key it falls back to the
same text, as before. After its end date an evergreen post stops coming back."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from spark.models import ActivityLog, Post, PostStatus, PostTarget, SocialAccount
from spark.services import ai as ai_svc
from spark.services import evergreen
from tests.api.conftest import API


async def _acc(db, brand) -> SocialAccount:
    return await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))


async def _evergreen(db, brand, **kw) -> Post:
    acc = await _acc(db, brand)
    long_ago = datetime.now(UTC) - timedelta(days=40)
    p = Post(
        brand_id=brand.id,
        content="Our story, always worth retelling",
        status=PostStatus.published,
        scheduled_at=long_ago,
        evergreen=True,
        recycle_every_days=30,
        **kw,
    )
    p.targets = [
        PostTarget(
            account_id=acc.id,
            status=PostStatus.published,
            scheduled_at=long_ago,
            published_at=long_ago,
            content_override="Our story, the LinkedIn cut",
        )
    ]
    db.add(p)
    await db.commit()
    return p


async def _copies(db, p) -> list[Post]:
    rows = (await db.execute(select(Post).where(Post.recycled_from_id == p.id))).scalars().all()
    for c in rows:
        await db.refresh(c, ["targets"])
    return list(rows)


class FakeAI:
    calls: list = []

    async def rewrite(self, brand, text, instruction, platform=None):
        FakeAI.calls.append((text, instruction, platform))
        return "Ten years in, the story from the other side of the counter"


async def test_rewrite_on_makes_a_new_angle_draft(db, brand, monkeypatch):
    FakeAI.calls = []
    monkeypatch.setattr(ai_svc, "ContentAI", lambda **kw: FakeAI())
    p = await _evergreen(db, brand, evergreen_rewrite=True)
    assert await evergreen.recycle(db) == 1
    [copy] = await _copies(db, p)
    assert copy.content == "Ten years in, the story from the other side of the counter"
    assert copy.status == PostStatus.draft and copy.scheduled_at is None
    assert copy.proposed_for is not None and copy.source == "evergreen"
    assert all(t.status == PostStatus.draft and t.content_override is None for t in copy.targets)
    text, instruction, platform = FakeAI.calls[0]
    assert text == "Our story, always worth retelling" and "angle" in instruction
    log = await db.scalar(select(ActivityLog).where(ActivityLog.object_id == copy.id))
    assert log is not None and "new angle" in log.summary
    # the waiting draft holds back the next copy
    assert await evergreen.recycle(db) == 0


async def test_rewrite_without_ai_falls_back_to_the_same_text(db, brand, monkeypatch):
    def no_ai(**kw):
        raise ai_svc.AIUnavailable("No AI key")

    monkeypatch.setattr(ai_svc, "ContentAI", no_ai)
    p = await _evergreen(db, brand, evergreen_rewrite=True)
    assert await evergreen.recycle(db) == 1
    [copy] = await _copies(db, p)
    assert copy.content == "Our story, always worth retelling"
    assert copy.status == PostStatus.scheduled
    assert copy.targets[0].content_override == "Our story, the LinkedIn cut"


async def test_rewrite_off_keeps_the_same_text_scheduled(db, brand, monkeypatch):
    monkeypatch.setattr(ai_svc, "ContentAI", lambda **kw: FakeAI())
    p = await _evergreen(db, brand)
    assert await evergreen.recycle(db) == 1
    [copy] = await _copies(db, p)
    assert copy.content == p.content and copy.status == PostStatus.scheduled


async def test_evergreen_stops_after_its_end_date(db, brand):
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    await _evergreen(db, brand, evergreen_until=yesterday)
    assert await evergreen.recycle(db) == 0
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    await _evergreen(db, brand, evergreen_until=tomorrow)
    assert await evergreen.recycle(db) == 1


async def test_end_date_and_rewrite_through_the_api(api, db, brand):
    acc = await _acc(db, brand)
    r = await api.post(
        f"{API}/brands/{brand.id}/posts",
        json={
            "content": "Evergreen with an end",
            "targets": [{"account_id": acc.id}],
            "action": "draft",
            "evergreen": True,
            "recycle_every_days": 14,
            "evergreen_until": "2027-03-01",
            "evergreen_rewrite": True,
        },
    )
    assert r.status_code in (200, 201), r.text
    body = r.json()
    post = body.get("post", body)
    assert post["evergreen_until"] == "2027-03-01" and post["evergreen_rewrite"] is True
    row = await db.get(Post, post["id"])
    assert row.evergreen_until == date(2027, 3, 1) and row.evergreen_rewrite is True
    # switching evergreen off clears both
    r = await api.patch(
        f"{API}/brands/{brand.id}/posts/{post['id']}",
        json={
            "content": "Evergreen with an end",
            "targets": [{"account_id": acc.id}],
            "action": "draft",
            "evergreen": False,
        },
    )
    assert r.status_code == 200, r.text
    await db.refresh(row)
    assert row.evergreen_until is None and row.evergreen_rewrite is False


async def test_a_winner_draft_does_not_hold_back_evergreen(db, brand):
    """A draft made from the winners card is not an evergreen comeback: the post still returns."""
    p = await _evergreen(db, brand)
    acc = await _acc(db, brand)
    draft = Post(
        brand_id=brand.id,
        content="A new angle someone left in drafts",
        status=PostStatus.draft,
        source="winner_angle",
        recycled_from_id=p.id,
    )
    draft.targets = [PostTarget(account_id=acc.id, status=PostStatus.draft)]
    db.add(draft)
    await db.commit()
    assert await evergreen.recycle(db) == 1


async def test_a_deleted_new_angle_draft_waits_for_the_next_round(db, brand, monkeypatch):
    """Deleting the draft means "not this time": no new draft (and AI call) every morning."""
    monkeypatch.setattr(ai_svc, "ContentAI", lambda **kw: FakeAI())
    p = await _evergreen(db, brand, evergreen_rewrite=True)
    now = datetime.now(UTC)
    assert await evergreen.recycle(db, now) == 1
    [copy] = await _copies(db, p)
    await db.delete(copy)
    await db.commit()
    assert await evergreen.recycle(db, now + timedelta(days=1)) == 0
    assert await evergreen.recycle(db, now + timedelta(days=31)) == 1
