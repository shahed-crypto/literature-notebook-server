# Literature Notebook: QR book activation + BCS question bank

The emergency MVP. It has three parts:

- **Backend API** (Python / FastAPI): OTP login, QR activation, the question bank, and access control.
- **Admin panel** at `/admin`: generate QR batches (5,000 codes take about 20 seconds), download a print-ready PDF and CSV, look up, cancel or re-issue codes, give a book to a user directly, and upload questions from Excel/CSV.
- **Reader app** at `/app`: a mobile web app. Readers log in with OTP, scan the QR with the camera (or type the code), then practise BCS previous questions and chapter-wise MCQs. If a reader scans the sticker with the phone's normal camera, the app opens straight to activation.

The reader app is a web app, so it works on any Android phone today without going through the Play Store. The native Android app can be built later on the same API, or this page can be wrapped in a WebView.

## How the QR security works (matches the brief)

| Brief requirement | How it is done |
|---|---|
| Unique, random, hard to guess | 20-character random code (100 bits) from `secrets`. Serial numbers like `ELN-B001-00042` are only for support. |
| Store only the hash | The database stores only the SHA-256 of each code. Raw codes exist only in the batch PDF/CSV, which you delete after printing. |
| Server-side check | All checks happen in `/api/activate`. The app just sends what it scanned. |
| Single use, atomic | One `UPDATE ... WHERE status='unused'` claims the code, and the access grant is in the same transaction. Tested with 20 people scanning one code at once: exactly 1 wins. |
| Permanent access | Access goes in `user_access` (entitlements), tied to the mobile number. Log in on any phone and the book is there. |
| Admin control | Cancel a code, cancel all unused codes in a batch (for a lost print run), re-issue a code (new sticker PDF), or grant/revoke a book for a mobile number. |
| Guessing protection | 10 wrong codes per hour per user, then blocked. OTP: 1 request per minute, 5 per hour, 5 wrong tries. |

Extra behaviour: if a reader who already owns the book scans a second copy, that second code is **not** used up.

Error messages match the brief: "Invalid QR code", "This QR code has already been used. Contact the publisher.", and "This code is not active".

## Run it locally (5 minutes)

```bash
pip install -r requirements.txt
DEV_MODE=1 uvicorn app.main:app --port 8000
```

- Admin: http://localhost:8000/admin (admin / change-me-now)
- Reader: http://localhost:8000/app (in DEV_MODE the OTP shows on screen)
- Full test: `python tests/test_flow.py 5000`

First steps in the admin panel: **Books** > add the book (short code e.g. `ELN`) > **Questions** > upload CSV > **QR codes** > generate.

## Going live (do these in order)

1. **Get a server and a domain.** Any VPS works (DigitalOcean, Vultr, or a local BD host), and so do Railway and Render. Point a subdomain such as `app.yourpublisher.com` to the server.
2. **HTTPS is required.** Phone browsers only allow camera access over HTTPS. Put Caddy or Nginx with Let's Encrypt in front. With Caddy, the whole config is: `app.yourpublisher.com { reverse_proxy localhost:8000 }`.
3. **Set the environment.** Copy `.env.example` to `.env` and set `PUBLIC_BASE_URL`, a strong `ADMIN_PASSWORD`, `DEV_MODE=0`, and your SMS gateway URL.
4. **Run it:**
   ```bash
   docker build -t litnotebook .
   docker run -d --restart=always --env-file .env -p 8000:8000 -v $PWD/data:/srv/data litnotebook
   ```
5. **Set `PUBLIC_BASE_URL` BEFORE you generate the codes you will print.** The URL is printed inside every QR code. If you change the domain later, old stickers still work when typed or scanned in the app, but phone-camera scans will open the old address.
6. **Run a pilot.** Generate 500 codes, print a few, and test scan > activate on 2-3 phones. Then generate the 5,000.
7. **After the press confirms the files, click "Delete print files"** on the batch. The codes keep working, and no raw codes stay on the server.
8. **Back up `data/`** (or use managed PostgreSQL with automatic backups via `DATABASE_URL`). If you lose the database, every printed sticker stops working.

## Sticker printing

The PDF is A4 with 24 stickers per page (4 x 6, dashed cut lines), so 5,000 codes come to 209 pages. Each sticker has the book name, the QR, the serial and the typeable code. Give the press the PDF, or the CSV if they use their own variable-data layout. To change the grid size, edit `COLS`, `ROWS` and `QR_SIZE` in `app/qrgen.py`. Place each sticker under a scratch-off, tamper-evident label inside the book.

## Question CSV format

`chapter, bcs_exam, year, question, option_a, option_b, option_c, option_d, correct, explanation`

- For BCS previous questions, set `bcs_exam` (e.g. `44th BCS`) and `year`. Leave it empty for chapter MCQs.
- `correct` can be A-D, 1-4, ক/খ/গ/ঘ, or the answer text.
- In Excel, save as **CSV UTF-8** so Bangla text is kept. See `static/sample_questions.csv`. The sample questions are placeholders and should be replaced with your real data.

## Not in this emergency build (the database is already ready for them)

Timed model tests with auto-submit, the native Android app, and Phase 2 items (payments, videos). The `user_access.source` column already allows `payment`, so paid access can be added later without changing the schema.
