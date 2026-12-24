from io import BytesIO

from docx import Document

from app.reports.export import build_docx, build_pdf


def report_data() -> dict:
    """Build representative report data for export tests."""
    return {
        "project": {
            "goal": "Build the Project Pilot dashboard",
            "deadline": "2 weeks",
            "created_at": "2026-12-22T10:00:00Z",
        },
        "generated_at": "2026-12-22T11:00:00Z",
        "health": {"status": "yellow", "explanation": "One task needs attention."},
        "progress": {
            "total": 2,
            "completed": 1,
            "in_progress": 1,
            "blocked": 0,
            "overdue": 0,
            "completion_percent": 50.0,
        },
        "tasks": [
            {
                "title": "Build dashboard",
                "status": "in_progress",
                "assignee": None,
                "priority": "high",
                "jira_key": "AIPM-12",
            }
        ],
        "risks": [],
        "summary": "The project is progressing.",
        "recommendations": ["Complete the dashboard."],
    }


def test_pdf_is_valid_sized_document() -> None:
    """Protect against generating an empty or malformed PDF export."""
    pdf_bytes = build_pdf(report_data())

    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 1024


def test_docx_contains_goal_task_and_unassigned() -> None:
    """Protect against omitting project and task details from the DOCX export."""
    document = Document(BytesIO(build_docx(report_data())))
    text = "\n".join(
        [paragraph.text for paragraph in document.paragraphs]
        + [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    )

    assert "Build the Project Pilot dashboard" in text
    assert "Build dashboard" in text
    assert "Unassigned" in text
    assert "Generated: 2026-12-22 11:00 UTC" in text
    assert "50.0%" in text


def test_empty_risks_are_explicitly_reported() -> None:
    """Protect against an empty risk register looking like omitted report content."""
    document = Document(BytesIO(build_docx(report_data())))
    text = "\n".join(
        [paragraph.text for paragraph in document.paragraphs]
        + [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    )

    assert "No risks identified." in text


def test_empty_task_list_does_not_crash() -> None:
    """Protect report generation when a valid project has no task rows to display."""
    data = report_data()
    data["tasks"] = []

    assert build_docx(data).startswith(b"PK")
    pdf_bytes = build_pdf(data)
    assert pdf_bytes.startswith(b"%PDF")
