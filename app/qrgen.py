"""Print-ready sticker sheets (PDF) and CSV for a QR batch.

Layout: A4, a grid of stickers with light cut guides. Each sticker has the book
name, the QR (vector, prints sharp at any size), the serial number and,
optionally, the code as text for manual entry.
"""
import csv
from pathlib import Path

import segno
from reportlab.lib.colors import Color, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from . import config
from .security import format_token

COLS, ROWS = 4, 6
MARGIN_X, MARGIN_Y = 8 * mm, 10 * mm
QR_SIZE = 30 * mm
GUIDE = Color(0.75, 0.75, 0.75)


def qr_payload(token: str) -> str:
    # Token goes in the URL fragment (#), which browsers never send to the
    # server, so it does not end up in web-server logs. Scanning with the
    # phone camera opens the reader app straight to activation.
    return f"{config.PUBLIC_BASE_URL}/app#t={token}"


def _draw_qr(c: canvas.Canvas, data: str, x: float, y: float, size: float):
    """Draw a QR as vector rectangles (horizontal runs merged) with a quiet zone."""
    matrix = segno.make(data, error="m", boost_error=False).matrix
    n = len(matrix) + 4  # 2-module quiet zone each side
    mod = size / n
    p = c.beginPath()
    for r, row in enumerate(matrix):
        yy = y + size - (r + 3) * mod
        col = 0
        while col < len(row):
            if row[col]:
                start = col
                while col < len(row) and row[col]:
                    col += 1
                p.rect(x + (start + 2) * mod, yy, (col - start) * mod, mod)
            else:
                col += 1
    c.drawPath(p, stroke=0, fill=1)


def _fit(c: canvas.Canvas, text: str, font: str, size: float, max_w: float) -> str:
    if c.stringWidth(text, font, size) <= max_w:
        return text
    while len(text) > 4 and c.stringWidth(text + "...", font, size) > max_w:
        text = text[:-1]
    return text + "..."


def build_pdf(target, book_name: str, batch_name: str, items: list[tuple[str, str]]):
    """target: file path or binary file object. items: list of (serial, raw_token)."""
    page_w, page_h = A4
    cell_w = (page_w - 2 * MARGIN_X) / COLS
    cell_h = (page_h - 2 * MARGIN_Y) / ROWS
    per_page = COLS * ROWS
    c = canvas.Canvas(target if hasattr(target, "write") else str(target), pagesize=A4)
    c.setTitle(f"{book_name} - {batch_name} - QR stickers")
    total_pages = (len(items) + per_page - 1) // per_page

    for i, (serial, token) in enumerate(items):
        pos = i % per_page
        if pos == 0 and i:
            c.showPage()
        if pos == 0:
            page_no = i // per_page + 1
            c.setFont("Helvetica", 7)
            c.setFillColor(GUIDE)
            c.drawString(MARGIN_X, page_h - MARGIN_Y + 3 * mm,
                         f"{book_name} | {batch_name} | page {page_no}/{total_pages} | "
                         f"{items[i][0]} to {items[min(i + per_page, len(items)) - 1][0]}")
            c.setFillColor(black)

        col, row = pos % COLS, pos // COLS
        x0 = MARGIN_X + col * cell_w
        y0 = page_h - MARGIN_Y - (row + 1) * cell_h

        c.setStrokeColor(GUIDE)
        c.setLineWidth(0.3)
        c.setDash(2, 2)
        c.rect(x0, y0, cell_w, cell_h)
        c.setDash()

        cx = x0 + cell_w / 2
        c.setFillColor(black)
        c.setFont("Helvetica-Bold", 7)
        c.drawCentredString(cx, y0 + cell_h - 5 * mm, _fit(c, book_name, "Helvetica-Bold", 7, cell_w - 4 * mm))

        qr_y = y0 + cell_h - 6.5 * mm - QR_SIZE
        _draw_qr(c, qr_payload(token), cx - QR_SIZE / 2, qr_y, QR_SIZE)

        c.setFont("Helvetica", 7)
        c.drawCentredString(cx, qr_y - 3 * mm, f"Serial: {serial}")
        if config.PRINT_TOKEN_TEXT:
            c.setFont("Courier-Bold", 7.5)
            c.drawCentredString(cx, qr_y - 6.5 * mm, format_token(token))
    c.save()


def build_csv(path: Path, book_name: str, batch_name: str, items: list[tuple[str, str]]):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["serial", "code", "qr_content", "book", "batch"])
        for serial, token in items:
            w.writerow([serial, format_token(token), qr_payload(token), book_name, batch_name])
