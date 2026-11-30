"""Leads from posts in the built app: a commenter who wrote their email is added to contacts from
the inbox, and Audience shows the post they came from."""

import tempfile
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.e2e.conftest import _start_server, _stop
from tests.e2e.test_spa_smoke import _sign_in, pytestmark  # noqa: F401  (skip without a build)


async def _seed(db_url: str, brand_id: int) -> None:
    from spark.models import InboxItem, Post, PostStatus, PostTarget, SocialAccount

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
        post = Post(brand_id=brand_id, content="Pre-order the holiday stollen", status="published")
        post.targets = [
            PostTarget(
                account_id=acc.id,
                status=PostStatus.published,
                published_at=now - timedelta(hours=5),
                remote_id="p-stollen",
                remote_url="https://www.instagram.com/p/stollen",
            )
        ]
        db.add(post)
        db.add(
            InboxItem(
                brand_id=brand_id,
                account_id=acc.id,
                kind="comment",
                external_id="c-1",
                thread_id="p-stollen",
                author_name="Dana Kim",
                text="Two please! Write me at dana.kim@example.com",
                received_at=now - timedelta(hours=1),
                post_at=now - timedelta(hours=5),
                post={"content": "Pre-order the holiday stollen"},
            )
        )
        await db.commit()
    await engine.dispose()


async def test_a_commenter_becomes_a_lead(page):
    db_url = f"sqlite+aiosqlite:///{tempfile.mkdtemp(prefix='spark-leads-')}/leads.db"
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

        await page.goto(url + "/inbox")
        rows = page.get_by_role("region", name="Conversations").get_by_role("listitem")
        await rows.filter(has_text="Two please!").first.click()
        await page.get_by_role("button", name="Add to contacts").first.click()
        dialog = page.get_by_role("dialog")
        email = dialog.get_by_label("Email")
        assert await email.input_value() == "dana.kim@example.com"
        assert await dialog.get_by_label("First name").input_value() == "Dana"
        assert await dialog.get_by_label("Last name").input_value() == "Kim"
        await dialog.get_by_role("button", name="Add to contacts").click()
        await page.get_by_text("dana.kim@example.com added to contacts").wait_for()
        await dialog.wait_for(state="detached")

        await page.goto(url + "/audience")
        row = page.get_by_role("row").filter(has_text="dana.kim@example.com")
        await row.get_by_text("Comment").wait_for()
        link = row.get_by_role("link", name="post on nova.ig")
        assert await link.get_attribute("href") == "https://www.instagram.com/p/stollen"
        assert errors == []
    finally:
        _stop(proc)
