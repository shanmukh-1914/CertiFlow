"""Certificate report generation and export service (CSV, Excel XLSX, and PDF)."""

import csv
import io
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.models import Certificate

EXPORT_HEADERS = [
    "Certificate ID",
    "Person Name",
    "Certificate Title",
    "Organizer",
    "Start Date",
    "End Date",
    "Duration",
    "Category",
    "Verification Status",
    "Created At",
]

_FORMULA_PREFIXES = ("=", "+", "-", "@")


def sanitize_spreadsheet_cell(value: object) -> str:
    """Format a cell value safely and neutralize spreadsheet formula injection."""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _format_certificate_row(certificate: Certificate, sanitize_formulas: bool = True) -> list[str]:
    """Extract the 10 allowed export columns from a Certificate ORM instance."""
    raw_values: list[str] = [
        str(certificate.id),
        certificate.person_name or "",
        certificate.certificate_title or "",
        certificate.organizer or "",
        certificate.start_date.isoformat() if certificate.start_date is not None else "",
        certificate.end_date.isoformat() if certificate.end_date is not None else "",
        certificate.duration or "",
        certificate.category or "",
        certificate.verification_status or "",
        certificate.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        if certificate.created_at is not None
        else "",
    ]
    if sanitize_formulas:
        return [sanitize_spreadsheet_cell(val) for val in raw_values]
    return raw_values


def get_filtered_certificates(
    db: Session,
    user_id: int,
    status: str | None = None,
    category: str | None = None,
    search: str | None = None,
    sort: str = "newest",
) -> list[Certificate]:
    """Query certificates owned by user_id with optional status, category, search, and sort."""
    stmt = select(Certificate).where(Certificate.user_id == user_id)

    cleaned_status = (status or "").strip().lower()
    if cleaned_status and cleaned_status != "all":
        stmt = stmt.where(Certificate.verification_status == cleaned_status)

    cleaned_category = (category or "").strip()
    if cleaned_category and cleaned_category.lower() not in {"all", "all categories"}:
        stmt = stmt.where(Certificate.category == cleaned_category)

    cleaned_search = (search or "").strip()
    if cleaned_search:
        pattern = f"%{cleaned_search}%"
        stmt = stmt.where(
            or_(
                Certificate.person_name.ilike(pattern),
                Certificate.certificate_title.ilike(pattern),
                Certificate.organizer.ilike(pattern),
            )
        )

    cleaned_sort = (sort or "newest").strip().lower()
    if cleaned_sort == "oldest":
        stmt = stmt.order_by(Certificate.created_at.asc(), Certificate.id.asc())
    else:
        stmt = stmt.order_by(Certificate.created_at.desc(), Certificate.id.desc())

    return list(db.scalars(stmt).all())


def generate_csv(certificates: list[Certificate]) -> bytes:
    """Generate UTF-8 BOM CSV bytes for Excel compatibility."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_HEADERS)

    for cert in certificates:
        writer.writerow(_format_certificate_row(cert, sanitize_formulas=True))

    return buffer.getvalue().encode("utf-8-sig")


def generate_xlsx(certificates: list[Certificate]) -> bytes:
    """Generate a formatted Excel (.xlsx) workbook of certificates."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Certificates"

    # Heading row
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(EXPORT_HEADERS))
    title_cell = sheet.cell(row=1, column=1, value="CertiFlow Certificate Report")
    title_cell.font = Font(name="Calibri", size=14, bold=True, color="493A2D")
    title_cell.alignment = Alignment(horizontal="left", vertical="center")
    sheet.row_dimensions[1].height = 26

    # Column header row
    header_fill = PatternFill(start_color="E9964D", end_color="E9964D", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for col_idx, header in enumerate(EXPORT_HEADERS, start=1):
        cell = sheet.cell(row=2, column=col_idx, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
    sheet.row_dimensions[2].height = 22

    # Data rows
    for row_idx, cert in enumerate(certificates, start=3):
        row_values = _format_certificate_row(cert, sanitize_formulas=True)
        for col_idx, val in enumerate(row_values, start=1):
            data_cell = sheet.cell(row=row_idx, column=col_idx, value=val)
            data_cell.alignment = Alignment(horizontal="left", vertical="center")

    # Auto-fit column widths with sensible bounds
    for col_idx, header in enumerate(EXPORT_HEADERS, start=1):
        max_len = len(header)
        for row_idx in range(3, len(certificates) + 3):
            cell_val = str(sheet.cell(row=row_idx, column=col_idx).value or "")
            if len(cell_val) > max_len:
                max_len = len(cell_val)
        sheet.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 12), 42)

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def generate_pdf(certificates: list[Certificate]) -> bytes:
    """Generate a landscape PDF certificate report using ReportLab Platypus."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=24,
        rightMargin=24,
        topMargin=24,
        bottomMargin=24,
    )

    from reportlab.lib.styles import ParagraphStyle

    styles = getSampleStyleSheet()
    title_style = styles["Heading1"]
    title_style.textColor = colors.HexColor("#493A2D")
    meta_style = styles["Normal"]
    meta_style.textColor = colors.HexColor("#766556")
    cell_style = styles["Normal"]
    cell_style.fontSize = 8
    cell_style.leading = 10

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    elements = [
        Paragraph("CertiFlow Certificate Report", title_style),
        Paragraph(
            f"Generated: {generated_at} &nbsp;|&nbsp; Total Certificates: {len(certificates)}",
            meta_style,
        ),
        Spacer(1, 14),
    ]

    if not certificates:
        elements.append(Paragraph("No certificates match the selected criteria.", meta_style))
    else:
        table_data: list[list[object]] = [EXPORT_HEADERS]
        for cert in certificates:
            raw_row = _format_certificate_row(cert, sanitize_formulas=False)
            table_data.append(
                [Paragraph(escape(val or "—"), cell_style) for val in raw_row]
            )

        col_widths = [45, 85, 130, 95, 62, 62, 58, 78, 68, 90]
        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E9964D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, 0), 8.5),
                    ("ALIGN", (0, 0), (-1, -1), "LEFT"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F4EE")]),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D5C8B7")),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        elements.append(table)

    doc.build(elements)
    return buffer.getvalue()



def build_single_certificate_filename(certificate: Certificate, extension: str) -> str:
    """Build a safe download filename from custom_display_name (fallback certificate_title)."""
    import re

    raw = (
        getattr(certificate, "custom_display_name", None)
        or certificate.certificate_title
        or "certificate"
    )
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1F]+', "", str(raw)).strip()
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    if not cleaned:
        cleaned = f"certificate_{certificate.id}"
    cleaned = cleaned[:120]
    ext = extension.lstrip(".").lower()
    return f"{cleaned}.{ext}"


def _single_certificate_rows(certificate: Certificate, sanitize_formulas: bool = True) -> tuple[list[str], list[str]]:
    """Return headers and values for a single verified certificate export, preserving both display name and original title."""
    headers = [
        "Certificate ID",
        "Display Name",
        "Original Certificate Title",
        "Person Name",
        "Organizer",
        "Start Date",
        "End Date",
        "Duration",
        "Category",
        "Additional Details",
        "Verification Status",
        "Created At",
    ]
    display_name = (
        getattr(certificate, "custom_display_name", None)
        or certificate.certificate_title
        or ""
    )
    extra = getattr(certificate, "additional_details", None)
    if isinstance(extra, dict) and extra:
        extra_str = "; ".join(
            f"{k.replace('_', ' ').title()}: {', '.join(v) if isinstance(v, list) else v}"
            for k, v in extra.items()
            if v is not None and str(v).strip() != ""
        )
    else:
        extra_str = ""
    raw_values = [
        str(certificate.id),
        display_name,
        certificate.certificate_title or "",
        certificate.person_name or "",
        certificate.organizer or "",
        certificate.start_date.isoformat() if certificate.start_date is not None else "",
        certificate.end_date.isoformat() if certificate.end_date is not None else "",
        certificate.duration or "",
        certificate.category or "",
        extra_str,
        certificate.verification_status or "",
        certificate.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        if certificate.created_at is not None
        else "",
    ]
    if sanitize_formulas:
        raw_values = [sanitize_spreadsheet_cell(val) for val in raw_values]
    return headers, raw_values


def generate_single_certificate_csv(certificate: Certificate) -> bytes:
    """Generate UTF-8 CSV bytes for a single verified certificate."""
    headers, row = _single_certificate_rows(certificate, sanitize_formulas=True)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerow(row)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def generate_single_certificate_xlsx(certificate: Certificate) -> bytes:
    """Generate Excel .xlsx bytes for a single verified certificate."""
    headers, row = _single_certificate_rows(certificate, sanitize_formulas=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Certificate"
    ws.append(headers)
    ws.append(row)
    for col_idx, header in enumerate(headers, start=1):
        val = row[col_idx - 1]
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = max(
            14, min(42, max(len(header), len(val)) + 4)
        )
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def generate_single_certificate_pdf(certificate: Certificate) -> bytes:
    """Generate a formatted PDF document for a single verified certificate."""
    headers, row = _single_certificate_rows(certificate, sanitize_formulas=False)
    display_name = row[1] or "Certificate Details"

    out = io.BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=landscape(A4),
        leftMargin=28,
        rightMargin=28,
        topMargin=28,
        bottomMargin=28,
    )
    from reportlab.lib.styles import ParagraphStyle

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SingleCertTitle",
        parent=styles["Heading1"],
        fontSize=16,
        textColor=colors.HexColor("#101B35"),
        spaceAfter=10,
    )
    elements = [Paragraph(escape(display_name), title_style), Spacer(1, 6)]

    table_data = [["Field", "Value"]]
    for h, v in zip(headers, row):
        table_data.append([h, v or "Not Available"])

    table = Table(table_data, colWidths=[180, 560])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#101B35")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F5C84C")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD4E3")),
                ("BACKGROUND", (0, 1), (0, -1), colors.HexColor("#F4F6FA")),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(table)
    doc.build(elements)
    return out.getvalue()
