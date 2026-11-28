"""End-to-end test against a running server.

    DEV_MODE=1 uvicorn app.main:app --port 8000 &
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


def login_user(mobile):
    r = c.post("/api/auth/request-otp", json={"mobile": mobile})
    assert r.status_code == 200, r.text
    otp = r.json()["dev_otp"]
    r = c.post("/api/auth/verify-otp", json={"mobile": mobile, "code": otp})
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
ok(c.post("/api/auth/request-otp", json={"mobile": "12345"}).status_code == 400, "bad mobile rejected")
ok(c.get(f"/api/books/{book_id}/catalog", headers=u1).status_code == 403, "no content before activation")

# Activation
ok(c.post("/api/activate", headers=u1, json={"code": "ABCD-EFGH-JKMN-PQRS-TVWX"}).status_code == 404, "fake code -> Invalid QR code")
r = c.post("/api/activate", headers=u1, json={"code": rows[0]["qr_content"]})  # full URL as scanned
ok(r.status_code == 200 and not r.json()["already"], "real code (scanned URL) activates")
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

# Brute-force lockout
bad = login_user("01511000009")
codes = [c.post("/api/activate", headers=bad, json={"code": f"ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZ{i:02d}"}).status_code for i in range(12)]
ok(codes[-1] == 429, f"guessing locked out after limit {codes}")

stats = c.get("/admin/api/stats", headers=adm).json()
print("stats:", stats["qr"])
print("ALL PASSED")
