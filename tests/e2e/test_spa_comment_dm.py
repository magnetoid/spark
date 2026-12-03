"""Comment messages in the built app: with the install allowing them, the owner turns them on for
the brand in Settings → Inbox, adds an automation, and sees what went out."""

import tempfile
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.e2e.conftest import _start_server, _stop
from tests.e2e.test_spa_smoke import _sign_in, pytestmark  # noqa: F401  (skip without a build)


async def _seed(db_url: str, brand_id: int) -> None:
    from spark.models import SocialAccount

    engine = create_async_engine(db_url)
    async with AsyncSession(engine) as db:
        acc = SocialAccount(
            brand_id=brand_id,
            platform="instagram",
            provider="zernio",
            external_id="z-ig",
            handle="nova.ig",
        )
        acc.access_token = "tok"
        db.add(acc)
        await db.commit()
    await engine.dispose()


async def _sent(db_url: str, brand_id: int) -> None:
    """What the worker records after a message went out (the worker does not run here)."""
    from sqlalchemy import select

    from spark.models import AutomationSend, CommentAutomation, InboxItem

    engine = create_async_engine(db_url)
    async with AsyncSession(engine) as db:
        auto = await db.scalar(select(CommentAutomation))
        item = InboxItem(
            brand_id=brand_id,
            account_id=auto.account_id,
            kind="comment",
            external_id="c-1",
            thread_id="m-1",
            author_external_id="u1",
            author_name="Dana Kim",
            text="guide please",
            received_at=datetime.now(UTC) - timedelta(minutes=2),
        )
        db.add(item)
        await db.flush()
        db.add(
            AutomationSend(
                brand_id=brand_id,
                account_id=auto.account_id,
                automation_id=auto.id,
                inbox_item_id=item.id,
                person="u1",
                status="sent",
                message="Hi Dana!",
            )
        )
        await db.commit()
    await engine.dispose()


async def test_the_owner_sets_up_comment_messages(page):
    db_url = f"sqlite+aiosqlite:///{tempfile.mkdtemp(prefix='spark-cdm-')}/cdm.db"
    url, proc = _start_server(
        SPARK_DATABASE_URL=db_url,
        SPARK_ZERNIO_API_KEY="sk_test_e2e",
        SPARK_ZERNIO_BASE_URL="http://127.0.0.1:9/api/v1",
        SPARK_ALLOW_COMMENT_DM="true",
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
            c.patch(f"/api/v1/brands/{bid}", json={"auto_shorten_links": False})
        await _seed(db_url, bid)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await _sign_in(page, url)

        await page.goto(url + "/settings?tab=inbox")
        section = page.get_by_role("region", name="Comment messages")
        await section.get_by_text("Off: nothing is sent").wait_for()
        await section.get_by_role("switch", name="Comment messages for Nova Bakery").click()
        await page.get_by_text("Comment messages are on").wait_for()

        await section.get_by_role("button", name="Add an automation").click()
        dialog = page.get_by_role("dialog")
        await dialog.get_by_label("Name").fill("Free guide")
        await dialog.get_by_label("Keywords (comma separated)").fill("guide, send it")
        await dialog.get_by_label("Message").fill("Hi {name}! Here it is: https://nova.test/guide")
        await dialog.get_by_role("button", name="Add automation").click()
        await page.get_by_text("Automation added").wait_for()
        await dialog.wait_for(state="detached")
        await section.get_by_text("Free guide").wait_for()
        assert await section.get_by_role("switch", name="Free guide on").is_checked()

        await _sent(db_url, bid)
        await page.reload()
        latest = page.get_by_role("list", name="Latest comment messages")
        await latest.get_by_text("Dana Kim").wait_for()
        await section.get_by_text("1 today").wait_for()

        # the kill switch: off stops all of them
        await section.get_by_role("switch", name="Comment messages for Nova Bakery").click()
        await page.get_by_text("Comment messages are off").wait_for()
        assert errors == []
    finally:
        _stop(proc)
