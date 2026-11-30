"""Literature Notebook API: mobile+password accounts, QR book activation, question bank, admin."""
import csv
import hmac
import hashlib
import io
import json
import logging
import os
import random
import shutil
import zipfile
from datetime import timedelta

from fastapi import (BackgroundTasks, Depends, FastAPI, File, Form, Header,
                     HTTPException, Query, Request, UploadFile)
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config, profile, qrgen
from .db import (ActivationAttempt, AuthAttempt, AuthSession, Book, Chapter,
                 ExamResult, QrBatch, QrCode, Question, SessionLocal, User,
                 UserAccess, get_db, init_db, utcnow)
from .security import (hash_password, hash_qr_token, new_qr_token,
                       new_session_token, new_temp_password, normalize_bd_mobile,
                       normalize_token, sha256, verify_password, TOKEN_LEN)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("litnotebook")

app = FastAPI(title="Literature Notebook API", version="1.0")
STATIC = config.BASE_DIR / "static"


@app.on_event("startup")
def _startup():
    init_db()
    config.EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    if config.ADMIN_PASSWORD == "change-me-now":
        log.warning("ADMIN_PASSWORD is the default. Set a strong one before going live.")


# --------------------------------------------------------------------------
# Auth helpers
# --------------------------------------------------------------------------

def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Please log in.")
    return authorization[7:].strip()


def current_user(authorization: str | None = Header(None), db: Session = Depends(get_db)) -> User:
    s = db.get(AuthSession, sha256(_bearer(authorization)))
    if not s or s.is_admin or s.expires_at < utcnow():
        raise HTTPException(401, "Session expired. Please log in again.")
    return db.get(User, s.user_id)


def current_admin(authorization: str | None = Header(None), db: Session = Depends(get_db)) -> bool:
    s = db.get(AuthSession, sha256(_bearer(authorization)))
    if not s or not s.is_admin or s.expires_at < utcnow():
        raise HTTPException(401, "Admin session expired. Please log in again.")
    return True


def _new_session(db: Session, user_id: int | None, is_admin: bool, ttl: timedelta) -> str:
    token = new_session_token()
    db.add(AuthSession(token_hash=sha256(token), user_id=user_id, is_admin=is_admin,
                       expires_at=utcnow() + ttl))
    db.commit()
    return token


def _cover_url(book_id: int) -> str:
    return f"/api/books/{book_id}/cover"


def _has_access(db: Session, user_id: int, book_id: int) -> bool:
    return db.scalar(select(UserAccess.id).where(
        UserAccess.user_id == user_id, UserAccess.book_id == book_id,
        UserAccess.status == "active")) is not None


# --------------------------------------------------------------------------
# Reader: sign up / log in with mobile number + password
#
# There is no SMS. A reader makes an account with a mobile number and a
# password of their own. What proves they bought the real book is the QR code
# (see /api/activate below), not the phone number.
# --------------------------------------------------------------------------

class RegisterBody(BaseModel):
    mobile: str
    password: str
    name: str | None = None
    institution: str | None = None
    department: str | None = None
    passing_year: int | str | None = None


class ProfileBody(BaseModel):
    name: str | None = None
    institution: str | None = None
    department: str | None = None
    passing_year: int | str | None = None


class LoginBody(BaseModel):
    mobile: str
    password: str


class ChangePasswordBody(BaseModel):
    old_password: str
    new_password: str


def _client_ip(request: Request) -> str:
    # Behind Railway the real address is the LAST entry the platform appended.
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[-1].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _check_password_rules(password: str):
    if len(password) < config.MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {config.MIN_PASSWORD_LEN} characters.")
    if len(password) > 128:
        raise HTTPException(400, "Password is too long (maximum 128 characters).")


def _user_out(u: User) -> dict:
    return {"id": u.id, "mobile": u.mobile, "name": u.name, "institution": u.institution,
            "department": u.department, "passing_year": u.passing_year}


def _clean_name(name: str | None) -> str | None:
    return profile.clean_text(name, 80)


def _read_details(body) -> dict:
    """Validate name, institution, department and passing year. Anything that is
    given must be valid; what is missing is reported by the caller."""
    out = {}
    for f, limit, label in (("name", 80, "your name"), ("institution", 120, "your institution"),
                            ("department", 80, "your department")):
        v = getattr(body, f, None)
        if v is not None:
            t = profile.clean_text(v, limit)
            if not t:
                raise HTTPException(400, f"Please enter {label}.")
            out[f] = t
    if body.passing_year is not None:
        y = profile.clean_year(body.passing_year)
        if not y:
            raise HTTPException(400, f"Enter a valid passing year ({profile.MIN_YEAR}-{profile.MAX_YEAR}).")
        out["passing_year"] = y
    return out


@app.get("/api/public-config")
def public_config():
    return {"support": config.SUPPORT_CONTACT, "min_password": config.MIN_PASSWORD_LEN}


@app.post("/api/auth/register")
def register(body: RegisterBody, db: Session = Depends(get_db)):
    mobile = normalize_bd_mobile(body.mobile)
    if not mobile:
        raise HTTPException(400, "Enter a valid Bangladeshi mobile number (01XXXXXXXXX).")
    _check_password_rules(body.password)
    user = db.scalar(select(User).where(User.mobile == mobile))
    if user and user.password_hash:
        raise HTTPException(409, "This mobile number already has an account. Please log in.")
    details = _read_details(body)
    for f, label in (("name", "your name"), ("institution", "your institution"),
                     ("department", "your department"), ("passing_year", "your passing year")):
        if f not in details:
            raise HTTPException(400, f"Please enter {label}.")
    # A number with no password yet (e.g. a book granted by the publisher, or an
    # older test account) simply gets its password set here.
    if not user:
        user = User(mobile=mobile)
        db.add(user)
    user.password_hash = hash_password(body.password)
    for f, v in details.items():
        setattr(user, f, v)
    user.last_login_at = utcnow()
    try:
        db.commit()
    except IntegrityError:  # two sign-ups for the same number at the same moment
        db.rollback()
        raise HTTPException(409, "This mobile number already has an account. Please log in.")
    token = _new_session(db, user.id, False, timedelta(days=config.USER_SESSION_DAYS))
    return {"token": token, "user": _user_out(user)}


@app.post("/api/auth/login")
def login(body: LoginBody, request: Request, db: Session = Depends(get_db)):
    mobile = normalize_bd_mobile(body.mobile)
    if not mobile:
        raise HTTPException(400, "Enter a valid Bangladeshi mobile number (01XXXXXXXXX).")
    ip, now = _client_ip(request), utcnow()
    fails_mobile = db.scalar(select(func.count(AuthAttempt.id)).where(
        AuthAttempt.kind == "login", AuthAttempt.success.is_(False), AuthAttempt.mobile == mobile,
        AuthAttempt.created_at > now - timedelta(minutes=15)))
    fails_ip = db.scalar(select(func.count(AuthAttempt.id)).where(
        AuthAttempt.kind == "login", AuthAttempt.success.is_(False), AuthAttempt.ip == ip,
        AuthAttempt.created_at > now - timedelta(hours=1)))
    if fails_mobile >= config.LOGIN_FAILS_PER_MOBILE or fails_ip >= config.LOGIN_FAILS_PER_IP:
        raise HTTPException(429, "Too many wrong attempts. Please wait 15 minutes and try again.")
    user = db.scalar(select(User).where(User.mobile == mobile))
    ok = verify_password(body.password, user.password_hash if user else None)
    db.add(AuthAttempt(kind="login", mobile=mobile, ip=ip, success=ok))
    db.commit()
    if not ok:
        raise HTTPException(401, "Wrong mobile number or password.")
    user.last_login_at = now
    db.commit()
    token = _new_session(db, user.id, False, timedelta(days=config.USER_SESSION_DAYS))
    return {"token": token, "user": _user_out(user)}


@app.post("/api/profile")
def update_profile(body: ProfileBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    for f, v in _read_details(body).items():
        setattr(user, f, v)
    db.commit()
    return {"user": _user_out(user)}


@app.post("/api/auth/change-password")
def change_password(body: ChangePasswordBody, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(400, "Your current password is wrong.")
    _check_password_rules(body.new_password)
    user.password_hash = hash_password(body.new_password)
    db.commit()
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    s = db.get(AuthSession, sha256(_bearer(authorization)))
    if s:
        db.delete(s)
        db.commit()
    return {"ok": True}


@app.get("/api/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(UserAccess).where(UserAccess.user_id == user.id,
                                               UserAccess.status == "active")).all()
    return {
        "user": _user_out(user),
        "books": [{"id": a.book.id, "name": a.book.name, "edition": a.book.edition,
                   "cover": _cover_url(a.book.id),
                   "activated_at": a.granted_at.isoformat()} for a in rows],
    }


# --------------------------------------------------------------------------
# Reader: QR activation (the important part)
# --------------------------------------------------------------------------

def _book_out(b: Book) -> dict:
    return {"id": b.id, "name": b.name, "edition": b.edition, "cover": _cover_url(b.id)}


class ActivateBody(BaseModel):
    code: str = Field(..., description="Raw code, formatted code, or full QR content")


def _log_attempt(db: Session, user_id: int, ok: bool, result: str):
    db.add(ActivationAttempt(user_id=user_id, success=ok, result=result))
    db.commit()


@app.post("/api/activate")
def activate(body: ActivateBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    fails = db.scalar(select(func.count(ActivationAttempt.id)).where(
        ActivationAttempt.user_id == user.id, ActivationAttempt.success.is_(False),
        ActivationAttempt.created_at > utcnow() - timedelta(hours=1)))
    if fails >= config.ACTIVATION_FAILS_PER_HOUR:
        raise HTTPException(429, "Too many invalid attempts. Please try again in an hour.")

    token = normalize_token(body.code)
    if len(token) != TOKEN_LEN:
        _log_attempt(db, user.id, False, "invalid")
        raise HTTPException(404, "Invalid QR code.")
    th = hash_qr_token(token)
    qr = db.scalar(select(QrCode).where(QrCode.token_hash == th))

    # Check 1: is this a token we created?
    if not qr:
        _log_attempt(db, user.id, False, "invalid")
        raise HTTPException(404, "Invalid QR code.")
    # Check 3: has admin cancelled it?
    if qr.status == "cancelled":
        _log_attempt(db, user.id, False, "cancelled")
        raise HTTPException(410, "This code is not active.")
    # Check 2: already used?
    if qr.status == "activated":
        if qr.activated_by_user_id == user.id:
            return {"ok": True, "already": True, "book": _book_out(qr.book),
                    "message": "This book is already active on your account."}
        _log_attempt(db, user.id, False, "used")
        raise HTTPException(409, "This QR code has already been used. Contact the publisher.")

    # A user who already owns this book should not burn a second sticker.
    if _has_access(db, user.id, qr.book_id):
        return {"ok": True, "already": True, "book": _book_out(qr.book),
                "message": "You already have this book activated. This code was NOT used, "
                           "so it is still valid for another reader."}

    # Atomic claim: only one UPDATE can flip unused -> activated. If two people
    # scan at the same moment, the loser sees rowcount == 0.
    now = utcnow()
    try:
        res = db.execute(update(QrCode)
                         .where(QrCode.id == qr.id, QrCode.status == "unused")
                         .values(status="activated", activated_by_user_id=user.id, activated_at=now))
        if res.rowcount != 1:
            db.rollback()
            _log_attempt(db, user.id, False, "used")
            raise HTTPException(409, "This QR code has already been used. Contact the publisher.")
        access = db.scalar(select(UserAccess).where(UserAccess.user_id == user.id,
                                                    UserAccess.book_id == qr.book_id))
        if access:  # previously revoked row: re-activate it
            access.status, access.source, access.qr_code_id, access.granted_at = "active", "qr", qr.id, now
        else:
            db.add(UserAccess(user_id=user.id, book_id=qr.book_id, status="active",
                              source="qr", qr_code_id=qr.id, granted_at=now))
        db.add(ActivationAttempt(user_id=user.id, success=True, result="activated"))
        db.commit()  # code claim + access grant commit together, or not at all
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Activation conflict. Please try again.")
    return {"ok": True, "already": False, "book": _book_out(qr.book),
            "message": "Thank you for buying the original book."}


# --------------------------------------------------------------------------
# Reader: question bank (only for users with access)
# --------------------------------------------------------------------------

def _require_access(db: Session, user: User, book_id: int) -> Book:
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(404, "Book not found.")
    if not _has_access(db, user.id, book_id):
        raise HTTPException(403, "Scan the QR code inside your book to unlock this content.")
    return book


@app.get("/api/books/{book_id}/catalog")
def catalog(book_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    book = _require_access(db, user, book_id)
    ch_counts = dict(db.execute(select(Question.chapter_id, func.count(Question.id))
                                .where(Question.book_id == book_id)
                                .group_by(Question.chapter_id)).all())
    bcs = db.execute(select(Question.bcs_exam, func.max(Question.year), func.count(Question.id))
                     .where(Question.book_id == book_id, Question.bcs_exam.is_not(None))
                     .group_by(Question.bcs_exam)).all()
    def _exam_no(name):  # "44th BCS" -> 44, so the newest exam is listed first
        digits = "".join(ch for ch in name.split()[0] if ch.isdigit()) if name else ""
        return int(digits) if digits else 0
    bcs_sorted = sorted(bcs, key=lambda r: (-_exam_no(r[0]), -(r[1] or 0), r[0]))
    return {
        "book": _book_out(book),
        "chapters": [{"id": c.id, "name": c.name, "count": ch_counts.get(c.id, 0)}
                     for c in book.chapters if ch_counts.get(c.id)],
        "bcs_exams": [{"name": n, "year": y, "count": cnt} for n, y, cnt in bcs_sorted],
        "total": sum(ch_counts.values()),
    }


COVERS = STATIC / "covers"


@app.get("/api/books/{book_id}/cover")
def book_cover(book_id: int, db: Session = Depends(get_db)):
    """Cover picture. Put static/covers/<BOOKCODE>.jpg (or .png/.webp) to give one
    book its own cover; every other book falls back to static/covers/default.jpg."""
    book = db.get(Book, book_id)
    candidates = [COVERS / f"{book.code}.{ext}" for ext in ("jpg", "jpeg", "png", "webp")] if book else []
    candidates.append(COVERS / "default.jpg")
    for f in candidates:
        if f.is_file():
            return FileResponse(f, headers={"Cache-Control": "public, max-age=3600"})
    raise HTTPException(404, "No cover.")


def _q_out(q: Question) -> dict:
    return {"id": q.id, "text": q.text, "options": [q.option_a, q.option_b, q.option_c, q.option_d],
            "correct": "ABCD".index(q.correct), "explanation": q.explanation,
            "bcs_exam": q.bcs_exam, "year": q.year}


@app.get("/api/books/{book_id}/questions")
def questions(book_id: int, chapter_id: int | None = None, bcs_exam: str | None = None,
              shuffle: bool = False, limit: int = Query(500, le=3000),
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_access(db, user, book_id)
    stmt = select(Question).where(Question.book_id == book_id)
    if chapter_id:
        stmt = stmt.where(Question.chapter_id == chapter_id)
    if bcs_exam:
        stmt = stmt.where(Question.bcs_exam == bcs_exam)
    qs = list(db.scalars(stmt.order_by(Question.id)).all())
    if shuffle:
        random.shuffle(qs)
    return {"questions": [_q_out(q) for q in qs[:limit]]}


class ResultBody(BaseModel):
    book_id: int
    mode: str = "practice"
    label: str | None = None
    total: int
    correct: int
    wrong: int


@app.post("/api/results")
def save_result(body: ResultBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_access(db, user, body.book_id)
    db.add(ExamResult(user_id=user.id, book_id=body.book_id, mode=body.mode[:20],
                      label=(body.label or "")[:200], total=body.total,
                      correct=body.correct, wrong=body.wrong))
    db.commit()
    return {"ok": True}


@app.get("/api/results")
def my_results(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ExamResult).where(ExamResult.user_id == user.id)
                      .order_by(ExamResult.id.desc()).limit(100)).all()
    return {"results": [{"mode": r.mode, "label": r.label, "total": r.total, "correct": r.correct,
                         "wrong": r.wrong, "taken_at": r.taken_at.isoformat()} for r in rows]}


# --------------------------------------------------------------------------
# Admin: login, books
# --------------------------------------------------------------------------

class AdminLogin(BaseModel):
    username: str
    password: str


@app.post("/admin/api/login")
def admin_login(body: AdminLogin, db: Session = Depends(get_db)):
    ok = hmac.compare_digest(body.username, config.ADMIN_USERNAME) & \
        hmac.compare_digest(body.password, config.ADMIN_PASSWORD)
    if not ok:
        raise HTTPException(401, "Wrong username or password.")
    return {"token": _new_session(db, None, True, timedelta(hours=config.ADMIN_SESSION_HOURS))}


@app.get("/admin/api/stats")
def admin_stats(_: bool = Depends(current_admin), db: Session = Depends(get_db)):
    by_status = dict(db.execute(select(QrCode.status, func.count(QrCode.id)).group_by(QrCode.status)).all())
    return {
        "users": db.scalar(select(func.count(User.id))),
        "questions": db.scalar(select(func.count(Question.id))),
        "books": db.scalar(select(func.count(Book.id))),
        "qr": {"unused": by_status.get("unused", 0), "activated": by_status.get("activated", 0),
               "cancelled": by_status.get("cancelled", 0)},
        "public_base_url": config.PUBLIC_BASE_URL,
    }


class BookBody(BaseModel):
    code: str = Field(..., min_length=2, max_length=10, description="Short prefix for serials, e.g. ELN")
    name: str
    edition: str | None = None


@app.get("/admin/api/books")
def admin_books(_: bool = Depends(current_admin), db: Session = Depends(get_db)):
    books = db.scalars(select(Book).order_by(Book.id)).all()
    return {"books": [{"id": b.id, "code": b.code, "name": b.name, "edition": b.edition,
                       "chapters": [{"id": c.id, "name": c.name} for c in b.chapters]} for b in books]}


@app.post("/admin/api/books")
def admin_create_book(body: BookBody, _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    code = "".join(ch for ch in body.code.upper() if ch.isalnum())
    if len(code) < 2:
        raise HTTPException(400, "Book code must be letters/numbers, e.g. ELN.")
    b = Book(code=code, name=body.name.strip(), edition=(body.edition or "").strip() or None)
    db.add(b)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A book with this code already exists.")
    return {"id": b.id}


# --------------------------------------------------------------------------
# Admin: QR batches
# --------------------------------------------------------------------------

class BatchBody(BaseModel):
    book_id: int
    name: str = Field(..., min_length=1, max_length=200)
    quantity: int = Field(..., ge=1)


def _batch_dir(batch_id: int):
    return config.EXPORT_DIR / f"batch_{batch_id:04d}"


def _generate_batch(batch_id: int):
    """Runs in the background. Builds print files first, then saves hashes in
    one transaction, so we never have codes in the DB without a print file."""
    db = SessionLocal()
    out = _batch_dir(batch_id)
    try:
        batch = db.get(QrBatch, batch_id)
        book = batch.book
        items = [(f"{book.code}-B{batch.id:03d}-{i:05d}", new_qr_token())
                 for i in range(1, batch.quantity + 1)]
        out.mkdir(parents=True, exist_ok=True)
        safe = f"{book.code}_batch{batch.id:03d}_{batch.quantity}"
        qrgen.build_pdf(out / f"{safe}.pdf", book.name, batch.name, items)
        qrgen.build_csv(out / f"{safe}.csv", book.name, batch.name, items)
        now = utcnow()
        rows = [{"serial": s, "token_hash": hash_qr_token(t), "book_id": book.id,
                 "batch_id": batch.id, "status": "unused", "created_at": now} for s, t in items]
        for i in range(0, len(rows), 1000):
            db.execute(insert(QrCode), rows[i:i + 1000])
        batch.status = "ready"
        db.commit()
        log.info("Batch %s ready: %s codes", batch_id, len(rows))
    except Exception as e:  # noqa: BLE001
        log.exception("Batch %s failed", batch_id)
        db.rollback()
        shutil.rmtree(out, ignore_errors=True)
        batch = db.get(QrBatch, batch_id)
        batch.status, batch.error = "failed", str(e)[:500]
        db.commit()
    finally:
        db.close()


@app.post("/admin/api/batches")
def admin_create_batch(body: BatchBody, bg: BackgroundTasks, _: bool = Depends(current_admin),
                       db: Session = Depends(get_db)):
    if body.quantity > config.MAX_BATCH_SIZE:
        raise HTTPException(400, f"Maximum {config.MAX_BATCH_SIZE} codes per batch.")
    if not db.get(Book, body.book_id):
        raise HTTPException(404, "Book not found.")
    if body.quantity > 99999:
        raise HTTPException(400, "Maximum 99,999 codes per batch.")
    batch = QrBatch(book_id=body.book_id, name=body.name.strip(), quantity=body.quantity)
    db.add(batch)
    db.commit()
    bg.add_task(_generate_batch, batch.id)
    return {"id": batch.id, "status": batch.status}


@app.get("/admin/api/batches")
def admin_batches(_: bool = Depends(current_admin), db: Session = Depends(get_db)):
    batches = db.scalars(select(QrBatch).order_by(QrBatch.id.desc())).all()
    counts = {}
    for bid, st, n in db.execute(select(QrCode.batch_id, QrCode.status, func.count(QrCode.id))
                                 .group_by(QrCode.batch_id, QrCode.status)).all():
        counts.setdefault(bid, {})[st] = n
    out = []
    for b in batches:
        files = sorted(p.name for p in _batch_dir(b.id).glob("*")) if not b.files_purged else []
        out.append({"id": b.id, "book": b.book.name, "name": b.name, "quantity": b.quantity,
                    "status": b.status, "error": b.error, "files_purged": b.files_purged,
                    "created_at": b.created_at.isoformat(), "files": files,
                    "counts": counts.get(b.id, {})})
    return {"batches": out}


@app.get("/admin/api/batches/{batch_id}/file/{name}")
def admin_batch_file(batch_id: int, name: str, _: bool = Depends(current_admin)):
    path = (_batch_dir(batch_id) / name).resolve()
    if path.parent != _batch_dir(batch_id).resolve() or not path.is_file():
        raise HTTPException(404, "File not found (maybe purged).")
    return FileResponse(path, filename=name)


@app.post("/admin/api/batches/{batch_id}/purge")
def admin_purge_batch(batch_id: int, _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    """Delete the print files (they contain the raw codes). Codes keep working."""
    b = db.get(QrBatch, batch_id)
    if not b:
        raise HTTPException(404, "Batch not found.")
    shutil.rmtree(_batch_dir(batch_id), ignore_errors=True)
    b.files_purged = True
    db.commit()
    return {"ok": True}


@app.post("/admin/api/batches/{batch_id}/cancel")
def admin_cancel_batch(batch_id: int, reason: str = Form("Batch cancelled"),
                       _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    """Cancel every UNUSED code in a batch (e.g. a print run was lost or leaked)."""
    res = db.execute(update(QrCode).where(QrCode.batch_id == batch_id, QrCode.status == "unused")
                     .values(status="cancelled", cancelled_at=utcnow(), cancel_reason=reason))
    db.commit()
    return {"cancelled": res.rowcount}


# --------------------------------------------------------------------------
# Admin: single QR lookup / cancel / re-issue
# --------------------------------------------------------------------------

def _qr_out(q: QrCode) -> dict:
    return {"id": q.id, "serial": q.serial, "book": q.book.name, "status": q.status,
            "batch_id": q.batch_id, "created_at": q.created_at.isoformat(),
            "activated_by": q.activated_by.mobile if q.activated_by else None,
            "activated_at": q.activated_at.isoformat() if q.activated_at else None,
            "cancelled_at": q.cancelled_at.isoformat() if q.cancelled_at else None,
            "cancel_reason": q.cancel_reason, "replaces_qr_id": q.replaces_qr_id}


@app.get("/admin/api/qr")
def admin_qr_search(q: str = "", status: str = "", page: int = 1,
                    _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    stmt = select(QrCode)
    q = q.strip()
    if q:
        tok = normalize_token(q)
        conds = [QrCode.serial.ilike(f"%{q}%")]
        if len(tok) == TOKEN_LEN:  # admin pasted the code itself
            conds.append(QrCode.token_hash == hash_qr_token(tok))
        mob = normalize_bd_mobile(q)
        if mob:
            conds.append(QrCode.activated_by_user_id.in_(select(User.id).where(User.mobile == mob)))
        stmt = stmt.where(or_(*conds))
    if status:
        stmt = stmt.where(QrCode.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(QrCode.id).offset((max(page, 1) - 1) * 50).limit(50)).all()
    return {"total": total, "page": page, "items": [_qr_out(r) for r in rows]}


class CancelBody(BaseModel):
    reason: str = ""
    revoke_user_access: bool = False


@app.post("/admin/api/qr/{serial}/cancel")
def admin_qr_cancel(serial: str, body: CancelBody, _: bool = Depends(current_admin),
                    db: Session = Depends(get_db)):
    qr = db.scalar(select(QrCode).where(QrCode.serial == serial))
    if not qr:
        raise HTTPException(404, "Serial not found.")
    if body.revoke_user_access and qr.activated_by_user_id:
        db.execute(update(UserAccess).where(UserAccess.qr_code_id == qr.id)
                   .values(status="revoked", note=f"QR {serial} cancelled: {body.reason}"))
    qr.status, qr.cancelled_at, qr.cancel_reason = "cancelled", utcnow(), body.reason or None
    db.commit()
    return _qr_out(qr)


@app.post("/admin/api/qr/{serial}/reissue")
def admin_qr_reissue(serial: str, body: CancelBody, _: bool = Depends(current_admin),
                     db: Session = Depends(get_db)):
    """Cancel the old code and make a fresh one for the same book.
    Returns a one-sticker PDF. The new code is shown only this once."""
    old = db.scalar(select(QrCode).where(QrCode.serial == serial))
    if not old:
        raise HTTPException(404, "Serial not found.")
    if body.revoke_user_access and old.activated_by_user_id:
        db.execute(update(UserAccess).where(UserAccess.qr_code_id == old.id)
                   .values(status="revoked", note=f"QR {serial} re-issued: {body.reason}"))
    if old.status != "cancelled":
        old.status, old.cancelled_at = "cancelled", utcnow()
        old.cancel_reason = f"Re-issued. {body.reason}".strip()
    n = db.scalar(select(func.count(QrCode.id)).where(QrCode.serial.like(f"{serial}-R%"))) + 1
    token = new_qr_token()
    new = QrCode(serial=f"{serial}-R{n}", token_hash=hash_qr_token(token), book_id=old.book_id,
                 batch_id=None, status="unused", replaces_qr_id=old.id)
    db.add(new)
    db.commit()
    buf = io.BytesIO()
    qrgen.build_pdf(buf, old.book.name, "Replacement", [(new.serial, token)])
    return Response(buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{new.serial}.pdf"',
                             "X-New-Serial": new.serial})


# --------------------------------------------------------------------------
# Admin: users
# --------------------------------------------------------------------------

@app.get("/admin/api/users")
def admin_users(q: str = "", _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    stmt = select(User)
    if q.strip():
        mob = normalize_bd_mobile(q)
        stmt = stmt.where(User.mobile == mob) if mob else stmt.where(User.mobile.like(f"%{q.strip()}%"))
    users = db.scalars(stmt.order_by(User.id.desc()).limit(100)).all()
    out = []
    for u in users:
        acc = db.scalars(select(UserAccess).where(UserAccess.user_id == u.id)).all()
        out.append({"id": u.id, "mobile": u.mobile, "name": u.name, "institution": u.institution,
                    "department": u.department, "passing_year": u.passing_year, "has_password": bool(u.password_hash),
                    "created_at": u.created_at.isoformat(),
                    "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
                    "access": [{"book_id": a.book_id, "book": a.book.name, "status": a.status,
                                "source": a.source, "note": a.note,
                                "granted_at": a.granted_at.isoformat()} for a in acc]})
    return {"users": out}


@app.get("/admin/api/users.csv")
def admin_users_csv(_: bool = Depends(current_admin), db: Session = Depends(get_db)):
    """One row per reader, for Excel / Google Sheets analysis. No passwords."""
    quiz = {r[0]: r for r in db.execute(
        select(ExamResult.user_id, func.count(ExamResult.id), func.sum(ExamResult.total),
               func.sum(ExamResult.correct), func.max(ExamResult.taken_at)).group_by(ExamResult.user_id))}
    buf = io.StringIO()
    buf.write("\ufeff")  # so Excel shows Bangla names correctly
    w = csv.writer(buf)
    w.writerow(["mobile", "name", "institution", "department", "passing_year",
                "joined", "last_login", "books", "first_activation",
                "practice_sessions", "questions_answered", "correct_percent", "last_practice"])
    for u in db.scalars(select(User).order_by(User.id)):
        acc = db.scalars(select(UserAccess).where(UserAccess.user_id == u.id,
                                                  UserAccess.status == "active")).all()
        q = quiz.get(u.id)
        total = int(q[2] or 0) if q else 0
        w.writerow([u.mobile, u.name or "", u.institution or "", u.department or "",
                    u.passing_year or "", u.created_at.date(),
                    u.last_login_at.date() if u.last_login_at else "",
                    "; ".join(a.book.name for a in acc),
                    min((a.granted_at for a in acc), default="") and min(a.granted_at for a in acc).date(),
                    q[1] if q else 0, total,
                    round(100 * int(q[3] or 0) / total) if total else "",
                    q[4].date() if q and q[4] else ""])
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="readers.csv"'})


@app.post("/admin/api/users/{user_id}/reset-password")
def admin_reset_password(user_id: int, _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    """For readers who forgot their password. Makes a temporary one, shown once,
    and logs the reader out everywhere. They can change it inside the app."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found.")
    temp = new_temp_password()
    user.password_hash = hash_password(temp)
    db.execute(AuthSession.__table__.delete().where(AuthSession.user_id == user.id))
    db.commit()
    return {"mobile": user.mobile, "password": temp}


class GrantBody(BaseModel):
    mobile: str
    book_id: int
    note: str = ""
    revoke: bool = False


@app.post("/admin/api/users/access")
def admin_grant(body: GrantBody, _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    """Grant (or revoke) a book directly, e.g. after verifying a complaint."""
    mob = normalize_bd_mobile(body.mobile)
    if not mob:
        raise HTTPException(400, "Invalid mobile number.")
    if not db.get(Book, body.book_id):
        raise HTTPException(404, "Book not found.")
    user = db.scalar(select(User).where(User.mobile == mob))
    if not user:
        user = User(mobile=mob)  # when they sign up with this number they will see the book
        db.add(user)
        db.flush()
    acc = db.scalar(select(UserAccess).where(UserAccess.user_id == user.id,
                                             UserAccess.book_id == body.book_id))
    status = "revoked" if body.revoke else "active"
    if acc:
        acc.status, acc.note = status, body.note or acc.note
        if not body.revoke:
            acc.source = "admin"
    elif not body.revoke:
        db.add(UserAccess(user_id=user.id, book_id=body.book_id, status="active",
                          source="admin", note=body.note or None))
    db.commit()
    return {"ok": True, "mobile": mob, "status": status}


# --------------------------------------------------------------------------
# Admin: questions
# --------------------------------------------------------------------------

def _chapter_id(db: Session, book_id: int, name: str | None, cache: dict) -> int | None:
    name = (name or "").strip()
    if not name:
        return None
    if name in cache:
        return cache[name]
    ch = db.scalar(select(Chapter).where(Chapter.book_id == book_id, Chapter.name == name))
    if not ch:
        sort = (db.scalar(select(func.max(Chapter.sort)).where(Chapter.book_id == book_id)) or 0) + 1
        ch = Chapter(book_id=book_id, name=name, sort=sort)
        db.add(ch)
        db.flush()
    cache[name] = ch.id
    return ch.id


def _parse_correct(val: str, opts: list[str]) -> str | None:
    v = (val or "").strip()
    if v.upper() in ("A", "B", "C", "D"):
        return v.upper()
    if v in ("1", "2", "3", "4"):
        return "ABCD"[int(v) - 1]
    if v.lower() in ("ক", "খ", "গ", "ঘ"):
        return "ABCD"["কখগঘ".index(v)]
    for i, o in enumerate(opts):  # the answer text itself
        if v and v.lower() == o.strip().lower():
            return "ABCD"[i]
    return None


def _year(val: str) -> int | None:
    digits = "".join(ch for ch in (val or "") if ch.isdigit())
    return int(digits) if len(digits) == 4 else None


@app.post("/admin/api/questions/import")
async def admin_import(book_id: int = Form(...), file: UploadFile = File(...),
                       _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    """CSV columns (header row required, Excel 'CSV UTF-8' works):
    chapter, bcs_exam, year, question, option_a, option_b, option_c, option_d, correct, explanation
    """
    if not db.get(Book, book_id):
        raise HTTPException(404, "Book not found.")
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "Save the file as 'CSV UTF-8' so Bangla text is kept.")
    reader = csv.DictReader(io.StringIO(text))
    reader.fieldnames = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
    need = {"question", "option_a", "option_b", "option_c", "option_d", "correct"}
    if not need.issubset(reader.fieldnames):
        raise HTTPException(400, f"Missing columns: {', '.join(sorted(need - set(reader.fieldnames)))}")
    cache, added, errors = {}, 0, []
    for n, row in enumerate(reader, start=2):
        row = {k: (v or "").strip() for k, v in row.items() if k}
        opts = [row["option_a"], row["option_b"], row["option_c"], row["option_d"]]
        if not row["question"] or not all(opts):
            errors.append(f"Row {n}: question or an option is empty")
            continue
        correct = _parse_correct(row["correct"], opts)
        if not correct:
            errors.append(f"Row {n}: 'correct' must be A/B/C/D, 1-4 or the answer text")
            continue
        db.add(Question(book_id=book_id, chapter_id=_chapter_id(db, book_id, row.get("chapter"), cache),
                        bcs_exam=row.get("bcs_exam") or None, year=_year(row.get("year", "")),
                        text=row["question"], option_a=opts[0], option_b=opts[1], option_c=opts[2],
                        option_d=opts[3], correct=correct, explanation=row.get("explanation") or None))
        added += 1
    db.commit()
    return {"added": added, "errors": errors[:200], "error_count": len(errors)}


class QuestionBody(BaseModel):
    book_id: int
    chapter: str | None = None
    bcs_exam: str | None = None
    year: int | None = None
    text: str
    options: list[str] = Field(..., min_length=4, max_length=4)
    correct: str
    explanation: str | None = None


@app.get("/admin/api/questions")
def admin_questions(book_id: int, q: str = "", chapter_id: int | None = None, bcs_exam: str = "",
                    page: int = 1, _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    stmt = select(Question).where(Question.book_id == book_id)
    if q.strip():
        stmt = stmt.where(Question.text.ilike(f"%{q.strip()}%"))
    if chapter_id:
        stmt = stmt.where(Question.chapter_id == chapter_id)
    if bcs_exam:
        stmt = stmt.where(Question.bcs_exam == bcs_exam)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Question.id.desc()).offset((max(page, 1) - 1) * 50).limit(50)).all()
    chapters = {c.id: c.name for c in db.scalars(select(Chapter).where(Chapter.book_id == book_id))}
    return {"total": total, "items": [{**_q_out(r), "chapter": chapters.get(r.chapter_id)} for r in rows]}


def _apply_question(db: Session, qn: Question, body: QuestionBody):
    correct = _parse_correct(body.correct, body.options)
    if not correct or not body.text.strip() or not all(o.strip() for o in body.options):
        raise HTTPException(400, "Question, all 4 options and a valid correct answer are required.")
    qn.book_id = body.book_id
    qn.chapter_id = _chapter_id(db, body.book_id, body.chapter, {})
    qn.bcs_exam = (body.bcs_exam or "").strip() or None
    qn.year = body.year
    qn.text = body.text.strip()
    qn.option_a, qn.option_b, qn.option_c, qn.option_d = [o.strip() for o in body.options]
    qn.correct = correct
    qn.explanation = (body.explanation or "").strip() or None


@app.post("/admin/api/questions")
def admin_add_question(body: QuestionBody, _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    qn = Question()
    _apply_question(db, qn, body)
    db.add(qn)
    db.commit()
    return {"id": qn.id}


@app.put("/admin/api/questions/{qid}")
def admin_edit_question(qid: int, body: QuestionBody, _: bool = Depends(current_admin),
                        db: Session = Depends(get_db)):
    qn = db.get(Question, qid)
    if not qn:
        raise HTTPException(404, "Question not found.")
    _apply_question(db, qn, body)
    db.commit()
    return {"id": qn.id}


@app.delete("/admin/api/questions/{qid}")
def admin_delete_question(qid: int, _: bool = Depends(current_admin), db: Session = Depends(get_db)):
    qn = db.get(Question, qid)
    if qn:
        db.delete(qn)
        db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# Static pages
# --------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/app")


@app.get("/app", include_in_schema=False)
def reader_app():
    return FileResponse(STATIC / "app.html", headers={"Cache-Control": "no-cache"})


@app.get("/admin", include_in_schema=False)
def admin_page():
    return FileResponse(STATIC / "admin.html", headers={"Cache-Control": "no-cache"})


# ---- Android app download (public page + admin upload) ----

APK_NAME = "LiteratureNotebook.apk"


def _apk_info() -> dict:
    f, m = config.APK_DIR / APK_NAME, config.APK_DIR / "meta.json"
    if not f.is_file():
        return {"available": False}
    try:
        meta = json.loads(m.read_text()) if m.is_file() else {}
    except Exception:
        meta = {}
    return {"available": True, "size": f.stat().st_size, "version": meta.get("version") or "",
            "uploaded_at": meta.get("uploaded_at"), "sha256": meta.get("sha256")}


@app.get("/api/apk-info")
def apk_info():
    i = _apk_info()
    return {k: i.get(k) for k in ("available", "size", "version", "uploaded_at")}


@app.get("/download", include_in_schema=False)
def download_page():
    return FileResponse(STATIC / "download.html", headers={"Cache-Control": "no-cache"})


@app.get("/download/" + APK_NAME, include_in_schema=False)
def download_apk():
    f = config.APK_DIR / APK_NAME
    if not f.is_file():
        raise HTTPException(404, "The app file is not uploaded yet.")
    return FileResponse(f, media_type="application/vnd.android.package-archive", filename=APK_NAME,
                        headers={"Cache-Control": "no-cache"})


@app.get("/admin/api/apk")
def admin_apk_info(_: bool = Depends(current_admin)):
    return _apk_info() | {"public_url": f"{config.PUBLIC_BASE_URL}/download"}


@app.post("/admin/api/apk")
async def admin_apk_upload(file: UploadFile = File(...), version: str = Form(""),
                           _: bool = Depends(current_admin)):
    """Replace the app file offered on /download. Must be a real Android package (.apk)."""
    config.APK_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.APK_DIR / (APK_NAME + ".part")
    limit = config.APK_MAX_MB * 1024 * 1024
    size, h = 0, hashlib.sha256()
    try:
        with open(tmp, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"File is too big (maximum {config.APK_MAX_MB} MB).")
                h.update(chunk)
                out.write(chunk)
        if not zipfile.is_zipfile(tmp) or "AndroidManifest.xml" not in zipfile.ZipFile(tmp).namelist():
            raise HTTPException(400, "This is not an Android app file. Choose the .apk file (not the .zip or .aab).")
        os.replace(tmp, config.APK_DIR / APK_NAME)
    finally:
        if tmp.exists():
            tmp.unlink()
    meta = {"version": " ".join(version.split())[:40], "uploaded_at": utcnow().isoformat(), "sha256": h.hexdigest()}
    (config.APK_DIR / "meta.json").write_text(json.dumps(meta))
    return _apk_info() | {"public_url": f"{config.PUBLIC_BASE_URL}/download"}


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")
