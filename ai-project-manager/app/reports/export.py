"""Pure DOCX and PDF rendering for Project Pilot reports."""

from html import escape
from io import BytesIO
from datetime import datetime, timezone

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def _cell_text(value: object, fallback: str = "") -> str:
    """Convert optional cell data into displayable text."""
    if value is None or value == "":
        return fallback
    return str(value)


def _completion_text(value: object) -> str:
    """Format completion as a one-decimal percentage."""
    if value is None or value == "":
        return ""
    return f"{float(value):.1f}%"


def _generated_at_text(value: object) -> str:
    """Format an ISO timestamp in UTC to minute precision."""
    if value is None or value == "":
        return ""
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _format_docx_table(table, widths: tuple[float, ...]) -> None:
    """Set readable column widths and repeat/keep table rows across pages."""
    table.autofit = False
    for row_index, row in enumerate(table.rows):
        row_properties = row._tr.get_or_add_trPr()
        no_split = OxmlElement("w:cantSplit")
        row_properties.append(no_split)
        if row_index == 0:
            repeat_header = OxmlElement("w:tblHeader")
            repeat_header.set(qn("w:val"), "true")
            row_properties.append(repeat_header)
        for column_index, cell in enumerate(row.cells):
            cell.width = Inches(widths[column_index])
            if row_index == 0:
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.keep_with_next = True


def build_docx(data: dict) -> bytes:
    """Render report data into a DOCX document and return its bytes."""
    document = Document()
    section = document.sections[0]
    section.top_margin = Inches(0.65)
    section.bottom_margin = Inches(0.65)
    section.left_margin = Inches(0.6)
    section.right_margin = Inches(0.6)

    project = data["project"]
    document.add_heading(_cell_text(project.get("goal"), "Project report"), level=0)
    document.add_paragraph(f"Deadline: {_cell_text(project.get('deadline'), 'Not specified')}")
    document.add_paragraph(f"Generated: {_generated_at_text(data.get('generated_at'))}")

    health = data["health"]
    document.add_heading("Health", level=1)
    document.add_paragraph(
        f"{_cell_text(health.get('status'))}: {_cell_text(health.get('explanation'))}"
    )

    progress = data["progress"]
    document.add_heading("Progress", level=1)
    progress_table = document.add_table(rows=1, cols=2)
    progress_table.style = "Light Shading Accent 1"
    progress_table.rows[0].cells[0].text = "Metric"
    progress_table.rows[0].cells[1].text = "Value"
    for label, key in (
        ("Total", "total"),
        ("Completed", "completed"),
        ("In progress", "in_progress"),
        ("Blocked", "blocked"),
        ("Overdue", "overdue"),
        ("Completion", "completion_percent"),
    ):
        cells = progress_table.add_row().cells
        cells[0].text = label
        cells[1].text = (
            _completion_text(progress.get(key))
            if key == "completion_percent"
            else _cell_text(progress.get(key))
        )
    _format_docx_table(progress_table, (3.0, 3.0))

    document.add_heading("Tasks", level=1)
    tasks_table = document.add_table(rows=1, cols=5)
    tasks_table.style = "Light Shading Accent 1"
    headers = ("Title", "Status", "Assignee", "Priority", "Jira key")
    for cell, label in zip(tasks_table.rows[0].cells, headers):
        cell.text = label
    for task in data.get("tasks", []):
        cells = tasks_table.add_row().cells
        values = (
            task.get("title"),
            task.get("status"),
            task.get("assignee") or "Unassigned",
            task.get("priority"),
            task.get("jira_key"),
        )
        for cell, value in zip(cells, values):
            cell.text = _cell_text(value)
    _format_docx_table(tasks_table, (2.1, 0.7, 1.35, 0.75, 1.3))

    risk_heading = document.add_heading("Risk register", level=1)
    risk_heading.paragraph_format.keep_with_next = True
    risks = data.get("risks", [])
    if not risks:
        document.add_paragraph("No risks identified.")
    else:
        risk_table = document.add_table(rows=1, cols=5)
        risk_table.style = "Light Shading Accent 1"
        headers = ("Task", "Score", "Severity", "Reason", "Recommendation")
        for cell, label in zip(risk_table.rows[0].cells, headers):
            cell.text = label
        for risk in risks:
            cells = risk_table.add_row().cells
            values = (
                risk.get("task_title"),
                risk.get("score"),
                risk.get("severity"),
                risk.get("reason"),
                risk.get("recommendation"),
            )
            for cell, value in zip(cells, values):
                cell.text = _cell_text(value)
        _format_docx_table(risk_table, (1.2, 0.5, 0.8, 1.8, 1.9))

    document.add_heading("Summary", level=1)
    document.add_paragraph(_cell_text(data.get("summary")))

    document.add_heading("Recommendations", level=1)
    for recommendation in data.get("recommendations", []):
        document.add_paragraph(str(recommendation), style="List Bullet")

    output = BytesIO()
    document.save(output)
    return output.getvalue()


def build_pdf(data: dict) -> bytes:
    """Render report data into a PDF using ReportLab Platypus."""
    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=letter,
        rightMargin=0.5 * inch,
        leftMargin=0.5 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
    )
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "ReportBody",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=7.5,
        leading=9,
        alignment=TA_LEFT,
        splitLongWords=1,
    )
    header_style = ParagraphStyle(
        "ReportTableHeader",
        parent=body_style,
        fontName="Helvetica-Bold",
        textColor=colors.white,
    )
    heading_style = ParagraphStyle(
        "CompactHeading",
        parent=styles["Heading2"],
        spaceBefore=5,
        spaceAfter=2,
        keepWithNext=True,
    )
    title_style = ParagraphStyle(
        "CompactTitle",
        parent=styles["Title"],
        fontSize=17,
        leading=20,
        spaceAfter=4,
    )

    def paragraph(value: object, style=body_style) -> Paragraph:
        return Paragraph(escape(_cell_text(value)), style)

    def make_table(
        headers: tuple[str, ...], rows: list[tuple], col_widths: tuple[float, ...]
    ) -> Table:
        table_data = [[paragraph(header, header_style) for header in headers]]
        table_data.extend(
            [paragraph(value, body_style) for value in row] for row in rows
        )
        table = Table(
            table_data,
            colWidths=col_widths,
            repeatRows=1,
            hAlign="LEFT",
        )
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#284b63")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#9aa7b2")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    project = data["project"]
    story = [
        paragraph(project.get("goal", "Project report"), title_style),
        paragraph(f"Deadline: {_cell_text(project.get('deadline'), 'Not specified')}"),
        paragraph(f"Generated: {_generated_at_text(data.get('generated_at'))}"),
        Spacer(1, 4),
        paragraph("Health", heading_style),
        paragraph(
            f"{_cell_text(data['health'].get('status'))}: "
            f"{_cell_text(data['health'].get('explanation'))}"
        ),
        Spacer(1, 6),
        paragraph("Progress", heading_style),
    ]
    progress = data["progress"]
    story.append(
        make_table(
            ("Metric", "Value"),
            [
                (
                    label,
                    _completion_text(progress.get(key))
                    if key == "completion_percent"
                    else progress.get(key, ""),
                )
                for label, key in (
                    ("Total", "total"),
                    ("Completed", "completed"),
                    ("In progress", "in_progress"),
                    ("Blocked", "blocked"),
                    ("Overdue", "overdue"),
                    ("Completion", "completion_percent"),
                )
            ],
            (120, 420),
        )
    )

    story.extend([Spacer(1, 3), paragraph("Tasks", heading_style)])
    tasks = data.get("tasks", [])
    story.append(
        make_table(
            ("Title", "Status", "Assignee", "Priority", "Jira key"),
            [
                (
                    task.get("title"),
                    task.get("status"),
                    task.get("assignee") or "Unassigned",
                    task.get("priority"),
                    task.get("jira_key"),
                )
                for task in tasks
            ],
            (135, 70, 100, 75, 160),
        )
    )

    story.extend([Spacer(1, 3), paragraph("Risk register", heading_style)])
    risks = data.get("risks", [])
    if not risks:
        story.append(paragraph("No risks identified."))
    else:
        story.append(
            make_table(
                ("Task", "Score", "Severity", "Reason", "Recommendation"),
                [
                    (
                        risk.get("task_title"),
                        risk.get("score"),
                        risk.get("severity"),
                        risk.get("reason"),
                        risk.get("recommendation"),
                    )
                    for risk in risks
                ],
                (80, 38, 55, 175, 192),
            )
        )

    story.extend(
        [
            Spacer(1, 3),
            paragraph("Summary", heading_style),
            paragraph(data.get("summary", "")),
            Spacer(1, 3),
            paragraph("Recommendations", heading_style),
        ]
    )
    recommendations = data.get("recommendations", [])
    if recommendations:
        story.append(
            ListFlowable(
                [ListItem(paragraph(recommendation)) for recommendation in recommendations],
                bulletType="bullet",
                leftIndent=16,
            )
        )

    document.build(story)
    return output.getvalue()
