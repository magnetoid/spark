"""Boosts in the built app: the owner sets caps, asks for a boost of a published post and approves
it by typing the amount. Zernio here is a closed local port, so its dry run fails: the boost keeps
waiting, with the reason shown, and nothing is spent."""

import tempfile
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.e2e.conftest import _start_server, _stop
from tests.e2e.test_spa_smoke import _sign_in, pytestmark  # noqa: F401  (skip without a build)


async def _seed(db_url: str, brand_id: int) -> None:
    from spark.models import Post, PostStatus, PostTarget, SocialAccount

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
        await db.flush()
        post = Post(brand_id=brand_id, content="Holiday stollen is back", status="published")
        post.targets = [
            PostTarget(
                account_id=acc.id,
                status=PostStatus.published,
                published_at=datetime.now(UTC) - timedelta(hours=3),
                remote_id="zp-1",
            )
        ]
        db.add(post)
        await db.commit()
    await engine.dispose()


async def test_the_owner_asks_and_approves_a_boost(page):
    db_url = f"sqlite+aiosqlite:///{tempfile.mkdtemp(prefix='spark-boost-')}/boost.db"
    url, proc = _start_server(
        SPARK_DATABASE_URL=db_url,
        SPARK_ZERNIO_API_KEY="sk_test_e2e",
        SPARK_ZERNIO_BASE_URL="http://127.0.0.1:9/api/v1",
        SPARK_ALLOW_BOOST="true",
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

        await page.goto(url + "/settings?tab=boosts")
        settings = page.get_by_role("region", name="Boost settings")
        await settings.get_by_role("switch", name="Boosts for Nova Bakery").click()
        await settings.get_by_label("Meta ad account ID").fill("act_123")
        await settings.get_by_label("Most for one boost").fill("100")
        await settings.get_by_label("Most in a month").fill("300")
        await settings.get_by_role("button", name="Save").click()
        await page.get_by_text("Boost settings saved").wait_for()

        boosts = page.get_by_role("region", name="Boosts", exact=True)
        await boosts.get_by_role("button", name="Boost a post").click()
        dialog = page.get_by_role("dialog")
        await dialog.get_by_label("Total budget (USD)").fill("40")
        await dialog.get_by_label("Countries (two-letter codes, optional)").fill("us, ca")
        await dialog.get_by_role("button", name="Ask for approval").click()
        await page.get_by_text("Boost requested").wait_for()
        await dialog.wait_for(state="detached")
        row = boosts.get_by_role("listitem").filter(has_text="Holiday stollen is back")
        await row.get_by_text("Waiting for approval").wait_for()
        await row.get_by_text("USD 40 over 7 days").wait_for()

        await row.get_by_role("button", name="Approve…").click()
        dialog = page.get_by_role("dialog")
        approve = dialog.get_by_role("button", name="Approve and spend USD 40")
        assert await approve.is_disabled()
        await dialog.get_by_label("Type 40 to approve").fill("40")
        await approve.click()
        # Zernio cannot be reached: its check fails, the boost keeps waiting, nothing is spent
        await page.get_by_text("Zernio's check failed").first.wait_for()
        await page.keyboard.press("Escape")
        await row.get_by_text("Waiting for approval").wait_for()
        assert errors == []
    finally:
        _stop(proc)
