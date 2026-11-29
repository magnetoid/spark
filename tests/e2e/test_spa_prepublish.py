"""Checks before publishing in the built app: the composer warns about a repeat of a scheduled
post and an image without alt text, and the alt text can be added right there."""

import re
import struct
import zlib
from datetime import UTC, datetime, timedelta

import httpx

from tests.e2e.test_spa_smoke import _sign_in, pytestmark  # noqa: F401  (skip without a build)

TEXT = "Fresh sourdough every Saturday morning, baked in our wood oven since 1998."


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"\x00" + b"\xc8\x50\x30" * 8  # one filter byte, then 8 pixels per row
    pixels = zlib.compress(raw * 8)
    head = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


async def test_the_composer_warns_before_publishing(page, server_url, seeded_brand, tmp_path):
    with httpx.Client(base_url=server_url, timeout=30) as c:
        s = c.get("/api/v1/session").json()
        c.headers["X-CSRF-Token"] = s["csrf_token"]
        r = c.post(
            "/api/v1/auth/login", json={"email": "e2e@example.com", "password": "sparkdev-e2e-1"}
        )
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        acc = c.get(f"/api/v1/brands/{seeded_brand}/accounts").json()[0]
        when = (datetime.now(UTC) + timedelta(days=3)).replace(microsecond=0)
        r = c.post(
            f"/api/v1/brands/{seeded_brand}/posts",
            json={
                "content": TEXT,
                "action": "schedule",
                "scheduled_at": when.isoformat(),
                "targets": [{"account_id": acc["id"]}],
            },
        )
        assert r.status_code in (200, 201), r.text

    img = tmp_path / "loaf.png"
    img.write_bytes(_png())
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await _sign_in(page, server_url)
    await page.get_by_role("button", name="New post").first.click()
    await page.get_by_placeholder(re.compile("What do you want to say")).fill(TEXT + "!")
    await page.locator("li", has_text=acc["handle"]).get_by_role("checkbox").first.check()
    await page.get_by_text(
        re.compile("Almost the same as the post on this channel from")
    ).wait_for()

    await page.locator('input[type="file"][multiple]').set_input_files(str(img))
    checks = page.get_by_role("list", name="Checks for the whole post")
    await checks.get_by_text("The image has no alt text.", exact=False).wait_for()
    await page.get_by_role("button", name="Add alt text for loaf.png").click()
    await page.get_by_label("Describe the image for people who can't see it").fill(
        "A round sourdough loaf on a wooden board"
    )
    await page.get_by_role("button", name="Save alt text").click()
    await page.get_by_role("button", name="Edit alt text for loaf.png").wait_for()
    await checks.wait_for(state="detached")
    assert not errors, errors
