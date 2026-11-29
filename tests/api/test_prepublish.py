"""Phase 4: checks before publishing. They warn and never block: images without alt text, more
hashtags than a network rewards, a repeat of a recent post on the same channel, two posts on one
channel too close together, and an X post with a link, which X's API charges more for."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from spark.config import get_settings
from spark.models import Media, Post, PostStatus, PostTarget, SocialAccount
from spark.services import prepublish
from tests.api.conftest import API
from tests.test_core import _new_token, _tool, mcp  # noqa: F401


async def _acc(db, brand) -> SocialAccount:
    return await db.scalar(select(SocialAccount).where(SocialAccount.brand_id == brand.id))


@pytest.fixture
async def zch(db, brand, monkeypatch):
    """Zernio channels on Instagram, Threads and X."""
    monkeypatch.setattr(get_settings(), "zernio_api_key", "sk_test")
    out = {}
    for platform in ("instagram", "threads", "x"):
        a = SocialAccount(
            brand_id=brand.id,
            platform=platform,
            provider="zernio",
            external_id=f"z-{platform}",
            handle=f"acme.{platform}",
        )
        a.access_token = "tok"
        db.add(a)
        out[platform] = a
    await db.commit()
    return out


async def _validate(api, brand, targets: dict, **extra):
    body = {"targets": {str(k): v for k, v in targets.items()}, "media_ids": [], **extra}
    r = await api.post(f"{API}/brands/{brand.id}/posts/validate", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def _post(db, brand, acc, text, *, status, at, user_id=None):
    p = Post(brand_id=brand.id, content=text, status=status, scheduled_at=at)
    t = PostTarget(account_id=acc.id, status=status, scheduled_at=at)
    if status == PostStatus.published:
        t.published_at = at
    p.targets = [t]
    db.add(p)
    await db.commit()
    return p


# ---- alt text --------------------------------------------------------------------------------------
async def test_images_without_alt_text_get_one_warning_for_the_post(api, db, brand):
    acc = await _acc(db, brand)
    imgs = [
        Media(brand_id=brand.id, filename=f"{n}.jpg", path=f"{n}.jpg", content_type="image/jpeg")
        for n in ("a", "b", "c")
    ]
    imgs[0].alt_text = "A red mug on a desk"
    vid = Media(brand_id=brand.id, filename="v.mp4", path="v.mp4", content_type="video/mp4")
    db.add_all([*imgs, vid])
    await db.commit()
    ids = [m.id for m in [*imgs, vid]]

    out = await _validate(api, brand, {acc.id: "New mugs are in"}, media_ids=ids)
    assert out["general"] == [
        "2 of 3 images have no alt text. Add it so screen readers can describe them."
    ]
    assert out["warnings"][str(acc.id)] == []  # said once for the post, not per channel

    for m in imgs:
        m.alt_text = "A mug"
    await db.commit()
    out = await _validate(api, brand, {acc.id: "New mugs are in"}, media_ids=ids)
    assert out["general"] == []


async def test_a_single_image_without_alt_text(api, db, brand):
    acc = await _acc(db, brand)
    m = Media(brand_id=brand.id, filename="a.jpg", path="a.jpg", content_type="image/png")
    db.add(m)
    await db.commit()
    out = await _validate(api, brand, {acc.id: "Hi"}, media_ids=[m.id])
    assert out["general"] == [
        "The image has no alt text. Add it so screen readers can describe it."
    ]


# ---- hashtags --------------------------------------------------------------------------------------
def test_hashtags_are_counted_outside_links():
    text = "Read https://example.com/page#about and #design #ux #Design"
    assert prepublish.hashtags(text) == ["#design", "#ux"]  # one per tag, case aside


async def test_more_hashtags_than_the_network_rewards(api, brand, zch):
    tags = " ".join(f"#tag{i}" for i in range(8))
    ig, th = zch["instagram"], zch["threads"]
    out = await _validate(api, brand, {ig.id: f"Autumn drop {tags}", th.id: "Autumn #drop #sale"})
    assert out["warnings"][str(ig.id)] == [
        "8 hashtags. On Instagram, more than 5 tends to hurt more than help."
    ]
    assert out["warnings"][str(th.id)] == ["2 hashtags. Threads uses only one topic tag per post."]

    out = await _validate(api, brand, {ig.id: "Autumn drop #autumn #mugs #sale"})
    assert out["warnings"][str(ig.id)] == []


# ---- repeats ---------------------------------------------------------------------------------------
async def test_a_repeat_of_a_recent_post_on_the_same_channel(api, db, brand, zch):
    acc, other = await _acc(db, brand), zch["instagram"]
    now = datetime.now(UTC)
    text = "Our autumn mugs are here. Twelve colours, all handmade in Porto."
    await _post(db, brand, acc, text, status=PostStatus.published, at=now - timedelta(days=5))
    old = await _post(
        db, brand, other, text, status=PostStatus.published, at=now - timedelta(days=40)
    )

    # small edits and a different link still count as the same post
    again = "Our autumn mugs are here! Twelve colours, all handmade in Porto https://x.co/a"
    out = await _validate(api, brand, {acc.id: again, other.id: again})
    when = (now - timedelta(days=5)).strftime("%b %-d")
    assert out["warnings"][str(acc.id)] == [
        f"Almost the same as the post on this channel from {when}. "
        "Networks tend to show repeats to fewer people."
    ]
    assert out["warnings"][str(other.id)] == []  # 40 days ago is long enough

    # editing that very post is not a repeat of itself
    out = await _validate(api, brand, {other.id: text}, post_id=old.id)
    assert out["warnings"][str(other.id)] == []

    out = await _validate(api, brand, {acc.id: "Something else entirely about our new teapots."})
    assert out["warnings"][str(acc.id)] == []


async def test_short_texts_are_not_called_repeats(api, db, brand):
    acc = await _acc(db, brand)
    now = datetime.now(UTC)
    await _post(db, brand, acc, "Thanks!", status=PostStatus.published, at=now - timedelta(days=1))
    out = await _validate(api, brand, {acc.id: "Thanks!"})
    assert out["warnings"][str(acc.id)] == []


# ---- spacing ---------------------------------------------------------------------------------------
async def test_two_posts_on_one_channel_too_close_together(api, db, brand, zch):
    ig, x = zch["instagram"], zch["x"]
    at = (datetime.now(UTC) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    mine = await _post(db, brand, ig, "Morning post", status=PostStatus.scheduled, at=at)
    await _post(db, brand, x, "Morning post on X", status=PostStatus.scheduled, at=at)

    when = (at + timedelta(minutes=20)).isoformat()
    out = await _validate(api, brand, {ig.id: "Second post", x.id: "Second post"}, when=when)
    assert out["warnings"][str(ig.id)] == [
        "Another post on this channel goes out 20 min before this one. "
        "Space them at least 1 h apart so they don't compete."
    ]
    assert out["warnings"][str(x.id)] == []  # X takes posts closer together

    before = (at - timedelta(minutes=45)).isoformat()
    out = await _validate(api, brand, {ig.id: "Second post"}, when=before)
    assert out["warnings"][str(ig.id)] == [
        "Another post on this channel goes out 45 min after this one. "
        "Space them at least 1 h apart so they don't compete."
    ]

    later = (at + timedelta(hours=2)).isoformat()
    out = await _validate(api, brand, {ig.id: "Second post"}, when=later)
    assert out["warnings"][str(ig.id)] == []

    # moving the scheduled post itself does not clash with its old time
    out = await _validate(api, brand, {ig.id: "Morning post"}, when=when, post_id=mine.id)
    assert out["warnings"][str(ig.id)] == []


async def test_x_spacing_is_shorter(api, db, brand, zch):
    x = zch["x"]
    at = (datetime.now(UTC) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    await _post(db, brand, x, "One", status=PostStatus.scheduled, at=at)
    out = await _validate(api, brand, {x.id: "Two"}, when=(at + timedelta(minutes=20)).isoformat())
    assert out["warnings"][str(x.id)] == []
    out = await _validate(api, brand, {x.id: "Two"}, when=(at + timedelta(minutes=10)).isoformat())
    assert out["warnings"][str(x.id)] == [
        "Another post on this channel goes out 10 min before this one. "
        "Space them at least 15 min apart so they don't compete."
    ]


# ---- X links ---------------------------------------------------------------------------------------
async def test_x_posts_with_a_link_cost_more(api, brand, zch):
    x, ig = zch["x"], zch["instagram"]
    note = (
        "X's API charges about 13 times more to publish a post with a link. "
        "Put the link in a reply if cost matters."
    )
    out = await _validate(api, brand, {x.id: "Read it: https://example.com/a", ig.id: "Read it"})
    assert out["warnings"][str(x.id)] == [note]
    assert out["warnings"][str(ig.id)] == []

    out = await _validate(api, brand, {x.id: "Read it"}, link="https://example.com/a")
    assert out["warnings"][str(x.id)] == [note]

    out = await _validate(api, brand, {x.id: "Just words"})
    assert out["warnings"][str(x.id)] == []


# ---- MCP -------------------------------------------------------------------------------------------
async def test_mcp_create_post_returns_the_warnings(mcp, db, brand, zch):  # noqa: F811
    token = await _new_token(mcp)
    err, data = await _tool(
        mcp,
        token,
        "create_post",
        content="New mugs https://example.com/mugs",
        channels=["acme.x", "acme.instagram"],
    )
    assert not err, data
    assert data["warnings"] == {"acme.x": [prepublish.X_LINK]}

    err, data = await _tool(mcp, token, "create_post", content="Plain words", channels=["acme"])
    assert not err and "warnings" not in data
