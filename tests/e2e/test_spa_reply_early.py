"""Reply early in the built app: Today points at the comment on a new post, the inbox lists it
first, and the reply score says how quickly such comments were answered."""

import tempfile
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.e2e.conftest import _start_server, _stop
from tests.e2e.test_spa_smoke import _sign_in, pytestmark  # noqa: F401  (skip without a build)


async def _seed(db_url: str, brand_id: int) -> None:
    from spark.models import InboxItem, SocialAccount

    engine = create_async_engine(db_url)
    async with AsyncSession(engine) as db:
        acc = SocialAccount(
            brand_id=brand_id,
            platform="instagram",
            provider="zernio",
            external_id="z-ig",
            handle="nova.ig",
        )
        db.add(acc)
        await db.flush()
        now = datetime.now(UTC)

        def comment(ext, author, text, received, post_at, **kw):
            db.add(
                InboxItem(
                    brand_id=brand_id,
                    account_id=acc.id,
                    kind="comment",
                    external_id=ext,
                    thread_id=kw.pop("thread", "p-old"),
                    author_name=author,
                    text=text,
                    received_at=received,
                    post_at=post_at,
                    post={"content": "Sourdough at dawn"},
                    **kw,
                )
            )

        # newer, but under a post from last week
        comment(
            "old", "Omar", "Still my favourite", now - timedelta(minutes=5), now - timedelta(days=6)
        )
        # under the post that went out three hours ago
        comment(
            "new",
            "Dana",
            "Do you bake on Sundays?",
            now - timedelta(hours=1),
            now - timedelta(hours=3, minutes=10),
            thread="p-new",
        )
        # last week's comments from a post's first day: four answered quickly, one the next day
        for i, minutes in enumerate((10, 20, 40, 90, 1500)):
            received = now - timedelta(days=6) + timedelta(hours=1, minutes=i)
            comment(
                f"past{i}",
                f"Guest {i}",
                "Lovely",
                received,
                now - timedelta(days=6),
                replied_at=received + timedelta(minutes=minutes),
                status="resolved",
            )
        await db.commit()
    await engine.dispose()


async def test_the_comment_on_a_new_post_comes_first(page):
    db_url = f"sqlite+aiosqlite:///{tempfile.mkdtemp(prefix='spark-reply-')}/reply.db"
    # a Zernio key makes the inbox available; the address is a closed local port, so nothing leaves
    url, proc = _start_server(
        SPARK_DATABASE_URL=db_url,
        SPARK_ZERNIO_API_KEY="sk_test_e2e",
        SPARK_ZERNIO_BASE_URL="http://127.0.0.1:9/api/v1",
    )
    try:
        with httpx.Client(base_url=url, timeout=30) as c:
            s = c.get("/api/v1/session").json()
            c.headers["X-CSRF-Token"] = s["csrf_token"]
            r = c.post(
                "/api/v1/auth/setup",
                json={
                    "name": "E2E Owner",
                    "email": "e2e@example.com",
                    "password": "sparkdev-e2e-1",
                },
            )
            c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
            bid = c.post("/api/v1/brands", json={"name": "Nova Bakery"}).json()["id"]
        await _seed(db_url, bid)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await _sign_in(page, url)

        # Today points at it, and the link opens the inbox on just those comments
        await page.get_by_role("link", name="1 comment on a new post to answer first").click()
        await page.get_by_role("heading", name="Inbox").wait_for()
        rows = page.get_by_role("region", name="Conversations").get_by_role("listitem")
        await rows.filter(has_text="Do you bake on Sundays?").wait_for()
        assert await rows.count() == 1
        new_posts = page.get_by_role("button", name="On new posts")
        assert await new_posts.get_attribute("aria-pressed") == "true"

        # everything that waits: the comment on the new post first, although the other is newer
        await page.get_by_role("button", name="Everything").click()
        await rows.filter(has_text="Still my favourite").wait_for()
        texts = await rows.all_inner_texts()
        assert len(texts) == 4, texts
        assert "On posts from the last 24 hours" in texts[0]
        assert "Dana" in texts[1] and "posted 3 h ago" in texts[1]
        assert texts[2].strip() == "Everything else"
        assert "Omar" in texts[3] and "posted" not in texts[3]

        # the reply score: four of last week's five were answered within two hours
        card = page.locator("section", has=page.get_by_role("heading", name="Reply score"))
        await card.get_by_text("80%").wait_for()
        await card.get_by_text("4 of 5 comments from a post's first 24 hours").wait_for()
        await card.get_by_text("Half of the replies came within 40 min.").wait_for()
        assert errors == []
    finally:
        _stop(proc)
