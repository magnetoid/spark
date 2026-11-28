"""Evergreen end date in the built app: set it in the composer and it is saved on the post."""

import re

import httpx

from tests.e2e.test_spa_smoke import _sign_in, pytestmark  # noqa: F401  (skip without a build)


async def test_evergreen_end_date_in_the_composer(page, server_url, seeded_brand):
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await _sign_in(page, server_url)
    await page.get_by_role("button", name="New post").first.click()
    textarea = page.get_by_placeholder(re.compile("What do you want to say"))
    await textarea.fill("Our story, with an end date")
    await page.locator("#c-evergreen").click()
    await page.locator("#c-evergreen-until").fill("2027-02-01")
    await page.get_by_role("radio", name="Save draft").check()
    await page.get_by_role("button", name="Save draft").click()
    await textarea.wait_for(state="hidden")  # saved and closed
    with httpx.Client(base_url=server_url, timeout=30) as c:
        s = c.get("/api/v1/session").json()
        c.headers["X-CSRF-Token"] = s["csrf_token"]
        r = c.post(
            "/api/v1/auth/login", json={"email": "e2e@example.com", "password": "sparkdev-e2e-1"}
        )
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        posts = c.get(f"/api/v1/brands/{seeded_brand}/posts", params={"status": "draft"}).json()
        items = posts["items"] if isinstance(posts, dict) else posts
        hit = [p for p in items if p["content"] == "Our story, with an end date"]
        assert hit and hit[0]["evergreen"] is True and hit[0]["evergreen_until"] == "2027-02-01"
    assert not errors, errors
