"""Three things to do this week, for the Monday digest.

Picked in order of what matters most, one pick per kind:
1. channels Spark can't publish to (or soon won't): reconnect them
2. channels with a weekly goal that is short of planned posts
3. channels without a goal that have nothing planned at all
4. a standout post from the last 30 days that nobody made more of yet
5. comments on new posts answered within two hours less than half the time
6. the channel whose best time stands out most

The week is the brand's own: the digest goes out Monday 07:00 UTC, which is still Sunday in the
Americas, and there the week ahead is next week.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from spark.models import Brand
from spark.services import best_times, channel_health, goals, reply_early, winners
from spark.services.posts import active_accounts
from spark.services.review import _short

MAX_PICKS = 3
SLOW_REPLIES_PCT = 50
GROWS = "posting every week is what grows accounts most"


def _names(handles: list[str]) -> str:
    return ", ".join(handles)


def _day(dt: datetime) -> str:
    return f"{dt:%b} {dt.day}"


def _times(v: float) -> str:
    return f"{v:g}×"


async def _reconnect(db: AsyncSession, brand: Brand, now: datetime) -> tuple[dict | None, set]:
    states = [(a, channel_health.health(a, now)) for a in await active_accounts(db, brand)]
    broken = {a.id for a, s in states if s == "reconnect"}
    due = [(a, s) for a, s in states if s in ("reconnect", "expiring")]
    if not due:
        return None, broken
    if len(due) == 1:
        a, state = due[0]
        if state == "reconnect":
            why = "Spark can't publish to it until you do."
        else:
            when = channel_health.expires_at(a).astimezone(ZoneInfo(brand.timezone))
            why = f"Its connection runs out on {_day(when)}."
        text = f"Reconnect {a.handle}"
    else:
        text = f"Reconnect {len(due)} channels: {_names([a.handle for a, _ in due])}"
        why = (
            "Spark can't publish to them until you do."
            if all(s == "reconnect" for _, s in due)
            else "Spark can't publish to them, or soon won't, until you do."
        )
    return {"kind": "reconnect", "text": text, "why": why, "link": "/channels"}, broken


def _goal(rows: list[dict]) -> dict | None:
    short = [r for r in rows if r["goal"] and r["needed"]]
    if not short:
        return None
    if len(short) == 1:
        r = short[0]
        n, planned = r["needed"], r["published"] + r["planned"]
        text = f"Schedule {n} more post{'s' if n != 1 else ''} for {r['handle']}"
        why = f"Its goal is {r['goal']} posts a week and {planned} is planned so far."
        if planned != 1:
            why = why.replace(" is planned", " are planned")
    else:
        total = sum(r["needed"] for r in short)
        text = f"Schedule {total} more posts across {len(short)} channels"
        parts = [f"{r['handle']} needs {r['needed']}" for r in short]
        why = f"{', '.join(parts[:-1])} and {parts[-1]} to meet their weekly goals."
    return {"kind": "goal", "text": text, "why": why, "link": "/publishing"}


def _empty(rows: list[dict]) -> dict | None:
    idle = [r for r in rows if not r["goal"] and not r["published"] and not r["planned"]]
    if not idle:
        return None
    if len(idle) == 1:
        text = f"Plan a post for {idle[0]['handle']}"
        why = f"Nothing is planned for it this week, and {GROWS}."
    else:
        text = f"Plan posts for {len(idle)} channels: {_names([r['handle'] for r in idle])}"
        why = f"Nothing is planned for them this week, and {GROWS}."
    return {"kind": "empty", "text": text, "why": why, "link": "/publishing"}


async def _winner(db: AsyncSession, brand: Brand, now: datetime) -> dict | None:
    found = (await winners.find(db, brand, now=now))["winners"]
    w = next((w for w in found if not w["follow_ups"]), None)
    if w is None:
        return None
    lift = f" did {_times(w['vs_usual'])} its usual" if w["vs_usual"] else " stood out"
    why = f'"{_short(w["text"], 60)}" on {w["handle"]}{lift}. Give it a new angle'
    missed = len(w["missed"])
    if missed:
        why += f", or share it to the {missed} channel{'s' if missed != 1 else ''} that missed it"
    return {
        "kind": "winner",
        "text": "Make more of your standout post",
        "why": why + ".",
        "link": "/analytics",
    }


async def _replies(db: AsyncSession, brand: Brand, now: datetime) -> dict | None:
    s = await reply_early.score(db, brand, now=now)
    if s.get("status") != "ready" or s.get("score") is None or s["score"] >= SLOW_REPLIES_PCT:
        return None
    return {
        "kind": "replies",
        "text": "Answer comments on new posts within two hours",
        "why": f"In the last {s['days']} days you answered {s['score']}% of them that fast.",
        "link": "/inbox?fresh=1",
    }


async def _best_time(db: AsyncSession, brand: Brand, now: datetime) -> dict | None:
    data = await best_times.find(db, brand, now=now)
    clear = [c for c in data["channels"] if c.get("clear") and c.get("slots")]
    if not clear:
        return None
    c = max(clear, key=lambda c: c["slots"][0]["vs_usual"])
    s = c["slots"][0]
    return {
        "kind": "best_time",
        "text": f"Post on {c['handle']} on {best_times.DAYS[s['weekday']]} at {s['hour']:02d}:00",
        "why": f"Its posts then did {best_times.vs_usual_text(s['vs_usual'])} against its usual, "
        f"over {s['posts']} posts.",
        "link": "/analytics",
    }


async def picks(db: AsyncSession, brand: Brand, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(brand.timezone))
    week_of = now + timedelta(days=1) if local.weekday() == 6 else now  # Sunday: the week ahead

    reconnect, broken = await _reconnect(db, brand, now)
    rows = [
        r
        for r in (await goals.channel_goals(db, brand, now=week_of))["channels"]
        if r["account_id"] not in broken
    ]
    out = [p for p in (reconnect, _goal(rows), _empty(rows)) if p]
    for more in (_winner, _replies, _best_time):
        if len(out) >= MAX_PICKS:
            break
        if p := await more(db, brand, now):
            out.append(p)
    return out[:MAX_PICKS]
