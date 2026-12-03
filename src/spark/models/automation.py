"""Comment-to-message replies: automations that answer a keyword comment with one private
message, and a row for every comment one of them looked at (sent, skipped or failed)."""

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from spark.db import Base, TimestampMixin


class CommentAutomation(TimestampMixin, Base):
    __tablename__ = "comment_automations"
    MATCH_MODES = ("word", "contains", "exact")
    PAUSED = ("daily_cap", "guardrails")

    id: Mapped[int] = mapped_column(primary_key=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("social_accounts.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    match_mode: Mapped[str] = mapped_column(String(16), default="word")
    message: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # only comments that arrive after this get a message; set each time it is turned on
    active_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_reason: Mapped[str | None] = mapped_column(String(24))  # daily_cap | guardrails
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class AutomationSend(TimestampMixin, Base):
    """One comment an automation acted on. Unique per comment: a comment gets one message ever."""

    __tablename__ = "automation_sends"
    STATUSES = ("sent", "skipped", "failed", "unknown")

    id: Mapped[int] = mapped_column(primary_key=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("social_accounts.id", ondelete="CASCADE"), index=True
    )
    automation_id: Mapped[int | None] = mapped_column(
        ForeignKey("comment_automations.id", ondelete="SET NULL"), index=True
    )
    inbox_item_id: Mapped[int] = mapped_column(
        ForeignKey("inbox_items.id", ondelete="CASCADE"), unique=True
    )
    person: Mapped[str] = mapped_column(String(255), index=True)  # the commenter's network id
    status: Mapped[str] = mapped_column(String(16))  # sent | skipped | failed | unknown
    reason: Mapped[str | None] = mapped_column(String(300))
    message: Mapped[str] = mapped_column(Text, default="")
    remote_id: Mapped[str | None] = mapped_column(String(255))
