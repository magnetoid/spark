"""Best times in the built app: one channel has a time that stands out, the other is still
learning and is pointed at the brand's times."""

import tempfile
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.e2e.conftest import _start_server, _stop
from tests.e2e.test_spa_smoke import _sign_in, pytestmark  # noqa: F401  (skip without a build)


async def _seed(db_url: str, brand_id: int) -> None:
    from spark.models import Metric, Post, PostStatus, PostTarget, SocialAccount

    engine = create_async_engine(db_url)
    async with AsyncSession(engine) as db:
        main = await db.scalar(
            select(SocialAccount).where(
                SocialAccount.brand_id == brand_id, SocialAccount.handle == "nova-main"
            )
        )
        today = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        monday = today - timedelta(days=today.weekday())
        # six Tuesdays at 09:00 (3%) and six Thursdays at 18:00 (1%), the last six weeks
        for k in range(1, 7):
            for days, hour, likes in ((1, 9, 30), (3, 18, 10)):
                at = (monday - timedelta(weeks=k) + timedelta(days=days)).replace(hour=hour)
                p = Post(brand_id=brand_id, content=f"Bread {k}", status=PostStatus.published)
                t = PostTarget(account_id=main.id, status=PostStatus.published, published_at=at)
                p.targets = [t]
                db.add(p)
                await db.flush()
                db.add(Metric(target_id=t.id, captured_at=at, impressions=1000, likes=likes))
        await db.commit()
    await engine.dispose()


async def test_best_times_on_analytics(page):
    db_url = f"sqlite+aiosqlite:///{tempfile.mkdtemp(prefix='spark-bt-')}/bt.db"
    url, proc = _start_server(SPARK_DATABASE_URL=db_url)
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
            for h in ("nova-main", "nova-two"):
                r = c.post(f"/api/v1/brands/{bid}/accounts/connect/dry_run", json={"handle": h})
                assert r.status_code == 201, r.text
        await _seed(db_url, bid)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await _sign_in(page, url)
        await page.goto(url + "/analytics")
        card = page.locator("section", has=page.get_by_role("heading", name="Best times to post"))
        main = card.get_by_role("listitem").filter(has_text="@nova-main")
        await main.get_by_text("Tue 09:00").wait_for()
        assert "+50%" in await main.inner_text() and "6 posts" in await main.inner_text()
        assert "Thu 18:00" in await main.inner_text()
        two = card.get_by_role("listitem").filter(has_text="@nova-two")
        await two.get_by_text("Still learning: 0 posts with numbers").wait_for()
        await card.get_by_text("Across the brand, for channels still learning").wait_for()
        assert errors == []
    finally:
        _stop(proc)
