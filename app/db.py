"""Database models.

Tables follow the brief: users, books, questions, qr_codes, user_access
(entitlements), exam_results — plus a few support tables (sessions, login
attempts, QR batches, activation attempts).

USER_ACCESS is the single source of truth for "who may use what". QR activation
writes to it today; paid videos / subscriptions can write to it later with a
different `source`, without any schema rebuild.
"""
from datetime import datetime, timezone

from sqlalchemy import (Boolean, DateTime, ForeignKey, Integer, String, Text,
                        UniqueConstraint, create_engine, event, Index)
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column, relationship,
                            sessionmaker)

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    mobile: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(120))
    password_hash: Mapped[str | None] = mapped_column(String(255))  # None = no password set yet
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # Optional "about you" answers (all picked from fixed lists, see app/profile.py).
    district: Mapped[str | None] = mapped_column(String(60))
    occupation: Mapped[str | None] = mapped_column(String(40))
    target_exam: Mapped[str | None] = mapped_column(String(40))
    bought_from: Mapped[str | None] = mapped_column(String(40))
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)


class AuthAttempt(Base):
    """Every login / sign-up try, used to slow down password guessing."""
    __tablename__ = "auth_attempts"
    __table_args__ = (Index("ix_auth_mobile_time", "mobile", "created_at"),
                      Index("ix_auth_ip_time", "ip", "created_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # login / register
    mobile: Mapped[str | None] = mapped_column(String(20))
    ip: Mapped[str | None] = mapped_column(String(64))
    success: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuthSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Book(Base):
    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)  # short prefix for serials, e.g. ELN
    name: Mapped[str] = mapped_column(String(200))
    edition: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    chapters: Mapped[list["Chapter"]] = relationship(back_populates="book", order_by="Chapter.sort")


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("book_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    book: Mapped[Book] = relationship(back_populates="chapters")


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    chapter_id: Mapped[int | None] = mapped_column(ForeignKey("chapters.id"), index=True)
    # BCS previous-question tag, e.g. "44th BCS". Empty for plain chapter MCQs.
    bcs_exam: Mapped[str | None] = mapped_column(String(50), index=True)
    year: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    option_a: Mapped[str] = mapped_column(Text)
    option_b: Mapped[str] = mapped_column(Text)
    option_c: Mapped[str] = mapped_column(Text)
    option_d: Mapped[str] = mapped_column(Text)
    correct: Mapped[str] = mapped_column(String(1))  # A / B / C / D
    explanation: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class QrBatch(Base):
    __tablename__ = "qr_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"))
    name: Mapped[str] = mapped_column(String(200))  # e.g. "First Edition 2026"
    quantity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="generating")  # generating/ready/failed
    error: Mapped[str | None] = mapped_column(Text)
    files_purged: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    book: Mapped[Book] = relationship()


class QrCode(Base):
    __tablename__ = "qr_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    serial: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # visible, for support only
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # SHA-256, never the raw token
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("qr_batches.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="unused", index=True)  # unused/activated/cancelled
    activated_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    replaces_qr_id: Mapped[int | None] = mapped_column(ForeignKey("qr_codes.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    book: Mapped[Book] = relationship()
    activated_by: Mapped[User | None] = relationship(foreign_keys=[activated_by_user_id])


class UserAccess(Base):
    """Entitlements: which user may use which book (later: course, video...)."""
    __tablename__ = "user_access"
    __table_args__ = (UniqueConstraint("user_id", "book_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active/revoked
    source: Mapped[str] = mapped_column(String(20), default="qr")  # qr/admin/payment
    qr_code_id: Mapped[int | None] = mapped_column(ForeignKey("qr_codes.id"))
    note: Mapped[str | None] = mapped_column(Text)
    granted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    book: Mapped[Book] = relationship()


class ActivationAttempt(Base):
    __tablename__ = "activation_attempts"
    __table_args__ = (Index("ix_attempt_user_time", "user_id", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    success: Mapped[bool] = mapped_column(Boolean)
    result: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ExamResult(Base):
    __tablename__ = "exam_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"))
    mode: Mapped[str] = mapped_column(String(20))  # practice/bcs/model_test
    label: Mapped[str | None] = mapped_column(String(200))  # chapter name / BCS exam / test name
    total: Mapped[int] = mapped_column(Integer)
    correct: Mapped[int] = mapped_column(Integer)
    wrong: Mapped[int] = mapped_column(Integer)
    taken_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


def make_engine(url: str):
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, pool_pre_ping=True, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(conn, _):
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return engine


if config.DATABASE_URL.startswith("sqlite:///"):
    from pathlib import Path
    Path(config.DATABASE_URL.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)

engine = make_engine(config.DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db():
    Base.metadata.create_all(engine)
    _migrate()


def _migrate():
    """create_all() makes missing tables but never adds columns to existing ones,
    so a database made by an older version gets its new columns here."""
    from sqlalchemy import inspect, text
    cols = {c["name"] for c in inspect(engine).get_columns("users")}
    wanted = {"password_hash": "VARCHAR(255)", "district": "VARCHAR(60)", "occupation": "VARCHAR(40)",
              "target_exam": "VARCHAR(40)", "bought_from": "VARCHAR(40)",
              "marketing_opt_in": "BOOLEAN DEFAULT 0", "last_login_at": "DATETIME"}
    for col, ddl in wanted.items():
        if col not in cols:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {col} {ddl}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
