# Literature Notebook: QR book activation + BCS question bank

The emergency MVP. It has three parts:

- **Backend API** (Python / FastAPI): mobile-number + password accounts, QR activation, the question bank, and access control.
- **Admin panel** at `/admin`: generate QR batches (5,000 codes take about 20 seconds), download a print-ready PDF and CSV, look up, cancel or re-issue codes, give a book to a user directly, and upload questions from Excel/CSV.
- **Reader app** at `/app`: a mobile web app. Readers sign up with a mobile number and a password of their own (no SMS, no OTP), scan the QR with the camera (or type the code), then practise BCS previous questions and chapter-wise MCQs. If a reader scans the sticker with the phone's normal camera, the app opens straight to activation.

After a successful activation the reader sees the book cover and "Thank you for buying the original book". Put your cover at `static/covers/default.jpg` (or `static/covers/<BOOKCODE>.jpg` for one specific book).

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
| Guessing protection | 10 wrong codes per hour per user, then blocked. Passwords: 8 wrong tries per mobile number in 15 minutes, then a 15-minute wait. Passwords are stored as scrypt hashes. |

**Forgot password?** There is no SMS, so the reader asks the publisher. In the admin panel go to **Users**, find the number, click **Reset password**, and send the temporary password shown (it appears once). The reader can change it inside the app (Account). Set `SUPPORT_CONTACT` (a phone number or WhatsApp) to show your contact on the login screen.

**Please note:** the phone number is not verified (there is no SMS), so what proves a reader bought the book is the QR code, not the number.

Extra behaviour: if a reader who already owns the book scans a second copy, that second code is **not** used up.

Error messages match the brief: "Invalid QR code", "This QR code has already been used. Contact the publisher.", and "This code is not active".

## Run it locally (5 minutes)

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

- Admin: http://localhost:8000/admin (admin / change-me-now)
- Reader: http://localhost:8000/app (create an account with any 01XXXXXXXXX number)
- Full test: `python tests/test_flow.py 5000`

First steps in the admin panel: **Books** > add the book (short code e.g. `ELN`) > **Questions** > upload CSV > **QR codes** > generate.

## Going live (do these in order)

1. **Get a server and a domain.** Any VPS works (DigitalOcean, Vultr, or a local BD host), and so do Railway and Render. Point a subdomain such as `app.yourpublisher.com` to the server.
2. **HTTPS is required.** Phone browsers only allow camera access over HTTPS. Put Caddy or Nginx with Let's Encrypt in front. With Caddy, the whole config is: `app.yourpublisher.com { reverse_proxy localhost:8000 }`.
3. **Set the environment.** Copy `.env.example` to `.env` and set `PUBLIC_BASE_URL`, a strong `ADMIN_PASSWORD`, and (optional) `SUPPORT_CONTACT`.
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

## Reader details (for analysis)
Sign-up asks for a name (required) and optional answers: district, occupation, exam being
prepared for, where the book was bought, and a "send me updates" tick-box. The lists live in
`app/profile.py`. In the admin panel, Users tab, "Download all readers (Excel)" gives one row per
reader with those answers plus books, practice sessions and score. Tip: make one QR batch per
shop/distributor and name the batch after it, so activations show where books actually sell.
