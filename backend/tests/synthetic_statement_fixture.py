"""
Sanitized synthetic bank-statement PDF fixture for CI & security tests.
Generates a structured multi-transaction bank statement PDF using ReportLab Platypus Table.
"""

from __future__ import annotations

import io
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle


def build_synthetic_statement_pdf() -> bytes:
    """Return a valid synthetic 5-transaction bank statement PDF (1 credit, 4 debits)."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter)
    data = [
        ["Tran Date", "Particulars", "Debit", "Credit", "Balance"],
        ["01-06-2023", "NEFT/CR/SALARY/ACME CORP", "", "50000.00", "60000.00"],
        ["03-06-2023", "UPI/DR/SWIGGY FOOD ORDER", "1500.00", "", "58500.00"],
        ["05-06-2023", "UPI/DR/MISC UNTAGGED VENDOR XYZ", "2500.00", "", "56000.00"],
        ["08-06-2023", "IMPS/DR/ELECTRICITY BILL", "3000.00", "", "53000.00"],
        ["10-06-2023", "UPI/DR/RENT PAYMENT", "12000.00", "", "41000.00"],
    ]
    table = Table(data, colWidths=[80, 220, 75, 75, 80])
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]))
    doc.build([table])
    return buf.getvalue()
