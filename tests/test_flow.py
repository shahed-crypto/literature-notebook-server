"""End-to-end test against a running server.

    uvicorn app.main:app --port 8000 &
    python tests/test_flow.py [quantity]
"""
import csv
import sys
import threading
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
QTY = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
c = httpx.Client(base_url=BASE, timeout=60)


def ok(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        sys.exit(1)


PW = "secret123"


def login_user(mobile, password=PW):
    """Sign up (or log in if the number already has an account)."""
    r = c.post("/api/auth/register", json={"mobile": mobile, "password": password, "name": "Test Reader"})
    if r.status_code == 409:
        r = c.post("/api/auth/login", json={"mobile": mobile, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


# Admin
adm = {"Authorization": "Bearer " + c.post("/admin/api/login", json={"username": "admin", "password": "change-me-now"}).json()["token"]}
ok(c.post("/admin/api/login", json={"username": "admin", "password": "x"}).status_code == 401, "wrong admin password rejected")
code = f"T{int(time.time()) % 100000}"
book_id = c.post("/admin/api/books", headers=adm, json={"code": code, "name": "English Literature Notebook", "edition": "First Edition 2026"}).json()["id"]

# Questions
with open(Path(__file__).parent.parent / "static" / "sample_questions.csv", "rb") as f:
    r = c.post("/admin/api/questions/import", headers=adm, data={"book_id": book_id}, files={"file": ("q.csv", f, "text/csv")})
ok(r.json()["added"] == 6 and r.json()["error_count"] == 0, f"CSV import incl. Bangla: {r.json()}")

# Batch
t0 = time.time()
batch_id = c.post("/admin/api/batches", headers=adm, json={"book_id": book_id, "name": "Pilot", "quantity": QTY}).json()["id"]
while True:
    b = next(x for x in c.get("/admin/api/batches", headers=adm).json()["batches"] if x["id"] == batch_id)
    if b["status"] != "generating":
        break
    time.sleep(1)
ok(b["status"] == "ready" and b["counts"].get("unused") == QTY, f"{QTY} codes generated in {time.time() - t0:.1f}s")
csv_name = next(f for f in b["files"] if f.endswith(".csv"))
rows = list(csv.DictReader(c.get(f"/admin/api/batches/{batch_id}/file/{csv_name}", headers=adm).text.splitlines()))
ok(len(rows) == QTY, "CSV has every code")
pdf_name = next(f for f in b["files"] if f.endswith(".pdf"))
ok(c.get(f"/admin/api/batches/{batch_id}/file/{pdf_name}", headers=adm).content[:4] == b"%PDF", "PDF downloadable")
ok(c.get(f"/admin/api/batches/{batch_id}/file/..%2F..%2Flitnotebook.db", headers=adm).status_code == 404, "path traversal blocked")

# Users
u1, u2, u3 = login_user("01711000001"), login_user("+8801811000002"), login_user("01911000003")
ok(c.post("/api/auth/register", json={"mobile": "12345", "password": PW}).status_code == 400, "bad mobile rejected")
ok(c.post("/api/auth/register", json={"mobile": "01711999999", "password": "123"}).status_code == 400, "short password rejected")
ok(c.post("/api/auth/register", json={"mobile": "01711000001", "password": "another-one", "name": "X"}).status_code == 409, "second sign-up on a used number blocked")
ok(c.post("/api/auth/login", json={"mobile": "01711000001", "password": "wrong-pass"}).status_code == 401, "wrong password rejected")
ok(c.post("/api/auth/login", json={"mobile": "+8801711000001", "password": PW}).status_code == 200, "login works with +880 format")
ok(c.post("/api/auth/login", json={"mobile": "01799999998", "password": PW}).status_code == 401, "unknown number rejected, same message")
ok(c.get("/api/me").status_code == 401, "no token -> 401")
ok(c.get("/api/public-config").json()["min_password"] == 6, "public config")
ok(c.get(f"/api/books/{book_id}/catalog", headers=u1).status_code == 403, "no content before activation")

# Activation
ok(c.post("/api/activate", headers=u1, json={"code": "ABCD-EFGH-JKMN-PQRS-TVWX"}).status_code == 404, "fake code -> Invalid QR code")
r = c.post("/api/activate", headers=u1, json={"code": rows[0]["qr_content"]})  # full URL as scanned
ok(r.status_code == 200 and not r.json()["already"], "real code (scanned URL) activates")
ok("original book" in r.json()["message"] and r.json()["book"]["cover"].endswith("/cover"), f"thank-you message + cover url: {r.json()['message']}")
cv = c.get(r.json()["book"]["cover"])
ok(cv.status_code == 200 and cv.headers["content-type"].startswith("image/"), "cover picture is served")
ok(c.get("/api/books/9999/cover").status_code == 200, "unknown book falls back to default cover")
ok(c.get("/api/me", headers=u1).json()["books"][0]["cover"].endswith("/cover"), "my books carry the cover")
r = c.post("/api/activate", headers=u1, json={"code": rows[0]["code"]})
ok(r.status_code == 200 and r.json()["already"], "same user re-scan is harmless")
r = c.post("/api/activate", headers=u2, json={"code": rows[0]["code"].lower()})
ok(r.status_code == 409 and "already been used" in r.json()["detail"], "second user blocked: already used")
r = c.post("/api/activate", headers=u1, json={"code": rows[1]["code"]})
ok(r.status_code == 200 and r.json()["already"], "owner scanning a 2nd copy does NOT burn it")
ok(c.get("/admin/api/qr", headers=adm, params={"q": rows[1]["serial"]}).json()["items"][0]["status"] == "unused", "2nd copy still unused")

cat = c.get(f"/api/books/{book_id}/catalog", headers=u1).json()
ok(cat["total"] == 6 and len(cat["bcs_exams"]) == 1, "content unlocked after activation")
qs = c.get(f"/api/books/{book_id}/questions", headers=u1, params={"bcs_exam": "Sample BCS"}).json()["questions"]
ok(len(qs) == 4, "BCS previous questions filter")
ok(c.post("/api/results", headers=u1, json={"book_id": book_id, "total": 4, "correct": 3, "wrong": 1}).status_code == 200, "result saved")

# Race: 20 users hit the same fresh code at once; exactly one may win.
racers = [login_user(f"0161100{i:04d}") for i in range(20)]
results = []
def hit(h):
    results.append(httpx.post(BASE + "/api/activate", headers=h, json={"code": rows[2]["code"]}, timeout=60).status_code)
threads = [threading.Thread(target=hit, args=(h,)) for h in racers]
[t.start() for t in threads]; [t.join() for t in threads]
ok(results.count(200) == 1 and results.count(409) == 19, f"race: exactly one winner {sorted(results)}")

# Admin cancel / reissue / grant
s3 = rows[3]["serial"]
c.post(f"/admin/api/qr/{s3}/cancel", headers=adm, json={"reason": "test"})
ok(c.post("/api/activate", headers=u3, json={"code": rows[3]["code"]}).status_code == 410, "cancelled -> not active")
r = c.post(f"/admin/api/qr/{rows[0]['serial']}/reissue", headers=adm, json={"reason": "complaint", "revoke_user_access": True})
ok(r.status_code == 200 and r.content[:4] == b"%PDF", f"reissue gives sticker PDF {r.headers.get('x-new-serial')}")
ok(c.get(f"/api/books/{book_id}/catalog", headers=u1).status_code == 403, "revoked user loses access")
c.post("/admin/api/users/access", headers=adm, json={"mobile": "01911000003", "book_id": book_id, "note": "complaint 12"})
ok(c.get(f"/api/books/{book_id}/catalog", headers=u3).status_code == 200, "admin direct grant works")

# Publisher grants a book to a number that has no account yet; the reader signs up later and sees it
c.post("/admin/api/users/access", headers=adm, json={"mobile": "01733000007", "book_id": book_id, "note": "pre-grant"})
late = login_user("01733000007")
ok(c.get(f"/api/books/{book_id}/catalog", headers=late).status_code == 200, "sign-up on a pre-granted number sees the book")

# Forgot password: admin resets, old password and old sessions stop working
users = c.get("/admin/api/users", headers=adm, params={"q": "01733000007"}).json()["users"]
ok(users[0]["has_password"] is True, "admin list shows has_password")
r = c.post(f"/admin/api/users/{users[0]['id']}/reset-password", headers=adm)
temp = r.json()["password"]
ok(r.status_code == 200 and len(temp) == 8, f"admin reset gives a temp password ({temp})")
ok(c.get("/api/me", headers=late).status_code == 401, "old session logged out after reset")
ok(c.post("/api/auth/login", json={"mobile": "01733000007", "password": PW}).status_code == 401, "old password stops working")
r = c.post("/api/auth/login", json={"mobile": "01733000007", "password": temp})
ok(r.status_code == 200, "temp password works")
h = {"Authorization": "Bearer " + r.json()["token"]}
ok(c.post("/api/auth/change-password", headers=h, json={"old_password": "nope", "new_password": "brand-new-1"}).status_code == 400, "change password needs the right current one")
ok(c.post("/api/auth/change-password", headers=h, json={"old_password": temp, "new_password": "brand-new-1"}).status_code == 200, "reader changes password")
ok(c.post("/api/auth/login", json={"mobile": "01733000007", "password": "brand-new-1"}).status_code == 200, "new password works")

# Password-guessing lockout: 8 wrong tries in 15 minutes, then even the right password waits
codes = [c.post("/api/auth/login", json={"mobile": "01711000001", "password": f"guess{i}"}).status_code for i in range(10)]
ok(codes[-1] == 429 and 429 not in codes[:7], f"password guessing locked out {codes}")
ok(c.post("/api/auth/login", json={"mobile": "01711000001", "password": PW}).status_code == 429, "right password also waits during lockout")

# Brute-force lockout
bad = login_user("01511000009")
codes = [c.post("/api/activate", headers=bad, json={"code": f"ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZ{i:02d}"}).status_code for i in range(12)]
ok(codes[-1] == 429, f"guessing locked out after limit {codes}")

stats = c.get("/admin/api/stats", headers=adm).json()
print("stats:", stats["qr"])
print("ALL PASSED")


# ---- profile data (name + optional answers) ----
r = c.post("/api/auth/register", json={"mobile": "01711000777", "password": PW})
ok(r.status_code == 400 and "name" in r.json()["detail"].lower(), "sign-up without a name is rejected")
r = c.post("/api/auth/register", json={"mobile": "01711000777", "password": PW, "name": "  Rahim   Uddin ",
           "district": "Rajshahi", "occupation": "Job seeker", "target_exam": "BCS", "bought_from": "Bookshop",
           "marketing_opt_in": True})
ok(r.status_code == 200 and r.json()["user"]["name"] == "Rahim Uddin" and r.json()["user"]["district"] == "Rajshahi", "name cleaned, answers saved")
H = {"Authorization": "Bearer " + r.json()["token"]}
r = c.post("/api/profile", headers=H, json={"district": "Not a district", "target_exam": "Bank job"})
ok(r.json()["user"]["district"] == "Rajshahi" and r.json()["user"]["target_exam"] == "Bank job", "invalid answer ignored (old kept), valid one saved")
ok(c.post("/api/profile", headers=H, json={"occupation": ""}).json()["user"]["occupation"] is None, "empty answer clears it")
ok(c.post("/api/profile", headers=H, json={"name": "  "}).status_code == 400, "empty name rejected in profile")
me_ = c.get("/api/me", headers=H).json()["user"]
ok(me_["name"] == "Rahim Uddin" and me_["marketing_opt_in"] is True, "/api/me returns profile")
ok("district" in c.get("/api/public-config").json()["profile_options"], "public-config lists options")
csvtxt = c.get("/admin/api/users.csv", headers=adm).text
ok("Rahim Uddin" in csvtxt and "Rajshahi" in csvtxt and "password" not in csvtxt.lower().split("\n")[1], "admin CSV export has readers")
print("PROFILE CHECKS PASSED")
