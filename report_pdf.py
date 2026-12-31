"""Business report in PDF: plain language, advice, charts and tables. No SQL."""
import re
from datetime import date
from pathlib import Path

import pandas as pd
from fpdf import FPDF

FONT_FOLDERS = [
    (Path("C:/Windows/Fonts"), "arial.ttf", "arialbd.ttf"),
    (Path("/usr/share/fonts/truetype/dejavu"), "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
]
NAVY, ACCENT, GREY = (21, 26, 51), (79, 70, 229), (110, 115, 135)


def fix(value) -> str:
    return str(value).replace("\u2011", "-").replace("\u202f", "\u00a0")


def show(value) -> str:
    """French number format: 12 347 or 188,11."""
    if isinstance(value, str):
        return fix(value)
    decimals = 0 if float(value).is_integer() else 2
    return f"{value:,.{decimals}f}".replace(",", "\u00a0").replace(".", ",")


def title(pdf: FPDF, text: str, size: float = 13) -> None:
    if pdf.get_y() > 235:  # do not leave a title alone at the bottom of a page
        pdf.add_page()
    pdf.ln(4)
    pdf.set_font("text", "B", size)
    pdf.set_text_color(*ACCENT)
    pdf.multi_cell(0, size * 0.55, fix(text), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)


def paragraph(pdf: FPDF, text: str, size: float = 10.5, colour=NAVY) -> None:
    pdf.set_font("text", "", size)
    pdf.set_text_color(*colour)
    pdf.multi_cell(0, size * 0.55, fix(text), markdown=True, new_x="LMARGIN", new_y="NEXT")


def chart(pdf: FPDF, table: pd.DataFrame) -> None:
    numbers = list(table.select_dtypes("number").columns)
    texts = [c for c in table.columns if c not in numbers]
    if len(table) < 2 or not numbers or (not texts and len(numbers) < 2):
        return
    label = texts[0] if texts else numbers.pop(0)
    key = re.compile("pct|percent|rate|share|avg|moy|taux|propor|amount|revenue|sales|montant|chiffre|total", re.I)
    value = next((c for c in numbers if key.search(c)), numbers[-1])
    data = table.head(24)
    top = data[value].max()
    if not top > 0 or data[value].min() < 0:
        return
    pdf.set_font("text", "", 8.5)
    pdf.set_text_color(*NAVY)
    pdf.set_fill_color(*ACCENT)
    for name, amount in zip(data[label], data[value]):
        if pdf.get_y() > 270:
            pdf.add_page()
        y = pdf.get_y()
        pdf.cell(48, 5, fix(name)[:30])
        width = 100 * amount / top if pd.notna(amount) else 0
        pdf.rect(pdf.l_margin + 50, y + 0.8, max(width, 0.3), 3.4, style="F")
        pdf.set_x(pdf.l_margin + 52 + width)
        pdf.cell(28, 5, show(amount), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)


def data_table(pdf: FPDF, table: pd.DataFrame) -> None:
    pdf.set_font("text", "", 8.5)
    pdf.set_text_color(*NAVY)
    pdf.set_draw_color(215, 218, 230)
    pdf.set_fill_color(255, 255, 255)  # the chart leaves a coloured fill
    with pdf.table(line_height=5, text_align="LEFT") as grid:
        grid.row([fix(c).replace("_", " ").capitalize() for c in table.columns])
        for values in table.head(24).itertuples(index=False):
            grid.row([show(v) for v in values])
    if len(table) > 24:
        paragraph(pdf, f"24 premières lignes sur {len(table)}.", 8, GREY)


def to_pdf(question: str, summary: str, sections: list[tuple[str, pd.DataFrame]]) -> bytes:
    folder, regular, bold = next(f for f in FONT_FOLDERS if (f[0] / f[1]).exists())
    pdf = FPDF()
    pdf.add_font("text", "", str(folder / regular))
    pdf.add_font("text", "B", str(folder / bold))
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()
    paragraph(pdf, f"Rapport d'analyse · {date.today():%d/%m/%Y}", 9, GREY)
    title(pdf, question, 18)

    for line in summary.split("\n"):
        line = line.strip()
        if line.startswith("#"):
            title(pdf, line.lstrip("# ").replace("**", ""))
        elif line and line != "---":
            paragraph(pdf, re.sub(r"^[*-] ", "• ", line).replace("`", ""))
        else:
            pdf.ln(1.5)

    if sections:
        pdf.add_page()
        title(pdf, "Les chiffres en détail", 16)
    for heading, table in sections:
        title(pdf, heading, 11)
        chart(pdf, table)
        data_table(pdf, table)
    return bytes(pdf.output())
