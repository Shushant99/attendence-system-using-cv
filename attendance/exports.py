"""One place that turns tabular data into a CSV, Excel or PDF download."""

import csv
import io

from django.http import HttpResponse

FORMATS = {
    'csv': ('text/csv; charset=utf-8', 'csv'),
    'xlsx': ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'xlsx'),
    'pdf': ('application/pdf', 'pdf'),
}


def safe_cell(value):
    """Neutralise spreadsheet formula injection (cells starting with = + - @)."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def _csv(headers, rows, title):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([title])
    writer.writerow([])
    writer.writerow(headers)
    writer.writerows(rows)
    return ('\ufeff' + out.getvalue()).encode('utf-8')  # BOM so Excel reads UTF-8 names correctly


def _xlsx(headers, rows, title):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = (title or 'Attendance')[:31].replace('/', '-')
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='243447')
        cell.alignment = Alignment(vertical='center')
    for row in rows:
        ws.append(list(row))
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    for idx, header in enumerate(headers, start=1):
        longest = max([len(str(header))] + [len(str(r[idx - 1])) for r in rows[:500]])
        ws.column_dimensions[get_column_letter(idx)].width = min(max(longest + 2, 10), 40)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _pdf(headers, rows, title):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4) if len(headers) > 5 else A4,
        leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=32, title=title,
    )
    styles = getSampleStyleSheet()
    data = [headers] + [[str(c) for c in r] for r in rows]
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#243447')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f1f4f8')]),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#cbd5e1')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    doc.build([Paragraph(escape(title), styles['Title']), Spacer(1, 8), table])
    return buffer.getvalue()


def tabular_response(request, filename, title, headers, rows):
    """Build the download in the format requested via ?format=csv|xlsx|pdf (default csv)."""
    fmt = request.GET.get('format', 'csv').lower()
    if fmt not in FORMATS:
        fmt = 'csv'
    rows = [[safe_cell(c) if isinstance(c, str) else c for c in row] for row in rows]
    builder = {'csv': _csv, 'xlsx': _xlsx, 'pdf': _pdf}[fmt]
    content_type, ext = FORMATS[fmt]
    response = HttpResponse(builder(headers, rows, title), content_type=content_type)
    safe_name = ''.join(ch if ch.isalnum() or ch in '-_.' else '_' for ch in filename)
    response['Content-Disposition'] = f'attachment; filename="{safe_name}.{ext}"'
    return response
