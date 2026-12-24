from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import Base
from app.database.repositories import (
    ProjectNotFoundError,
    ProjectRepository,
    ProjectTaskRepository,
)
from app.models.health import HealthStatus
from app.models.progress import ProgressOutput
from app.models.report import ReportOutput
from app.models.risk import RiskFlag
from app.reports.export import build_docx, build_pdf
from app.reports import service


@pytest.fixture
def project_database(tmp_path: Path) -> Iterator[tuple[sessionmaker, int]]:
    """Provide an isolated project/task database for report service tests."""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'report_service.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session: Session = session_factory()
    try:
        project_id = ProjectRepository(session).create(
            jira_project_key="AIPM",
            goal="Build a reporting dashboard",
            deadline="2 weeks",
            team_size=2,
        )
        ProjectTaskRepository(session).upsert_many(
            project_id,
            [
                {
                    "title": "Build dashboard",
                    "description": "Create the project dashboard.",
                    "priority": "high",
                    "estimated_days": 4,
                    "epic": "Frontend",
                    "jira_issue_key": "AIPM-101",
                    "jira_issue_id": "101",
                    "last_status": "in_progress",
                    "last_jira_status": "In Progress",
                    "last_synced_at": "2026-12-23T10:00:00+00:00",
                    "last_assignee": None,
                    "last_assignee_account_id": None,
                }
            ],
        )
        yield session_factory, project_id
    finally:
        session.close()
        engine.dispose()


def mock_refresh_and_reporting(monkeypatch: pytest.MonkeyPatch, session_factory) -> None:
    """Stub network/agent refresh and narrative generation for service tests."""
    progress = ProgressOutput(
        total_tasks=1,
        completed_tasks=0,
        in_progress_tasks=1,
        todo_tasks=0,
        blocked_tasks=0,
        completion_percent=0.0,
        overdue_task_titles=[],
        blocked_task_titles=[],
    )
    risks = [
        RiskFlag(
            task_title="Build dashboard",
            risk_level="medium",
            reason="Implementation remains in progress.",
            recommendation="Continue implementation.",
        )
    ]
    summary = {
        "progress": progress,
        "risks": risks,
        "register": [
            {
                "task_title": "Build dashboard",
                "score": 6,
                "risk_level": "medium",
                "reason": "Implementation remains in progress.",
                "recommendation": "Continue implementation.",
            }
        ],
        "health": HealthStatus(
            status="yellow", explanation="Yellow: One moderate risk is identified."
        ),
        "snapshot": {},
    }
    monkeypatch.setattr(service, "refresh_project", MagicMock(return_value=summary))
    monkeypatch.setattr(service, "SessionLocal", MagicMock(return_value=session_factory()))
    monkeypatch.setattr(
        service,
        "run_reporting_agent",
        MagicMock(
            return_value=ReportOutput(
                summary="The dashboard is progressing.",
                completed_count=0,
                total_count=1,
                completion_percent=0.0,
                top_risks=["Build dashboard: moderate risk"],
                recommendations=["Continue implementation."],
            )
        ),
    )


def test_report_payload_contains_export_keys_and_renders_documents(
    project_database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect the report service/export contract from missing fields or invalid documents."""
    session_factory, project_id = project_database
    mock_refresh_and_reporting(monkeypatch, session_factory)

    result = service.generate_project_report(project_id)

    assert set(result) == {
        "project",
        "generated_at",
        "health",
        "progress",
        "tasks",
        "risks",
        "summary",
        "recommendations",
    }
    assert result["project"]["goal"] == "Build a reporting dashboard"
    assert result["tasks"][0]["assignee"] is None
    assert result["risks"][0]["severity"] == "medium"
    assert result["summary"].startswith(
        "0 of 1 tasks complete (0.0%); 0 blocked; 0 overdue; 1 risk identified."
    )
    assert result["health"]["explanation"] == "One moderate risk is identified."
    assert build_docx(result).startswith(b"PK")
    assert build_pdf(result).startswith(b"%PDF")


def test_unassigned_task_is_represented_as_none(
    project_database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect against rendering a missing Jira assignee as a fabricated name."""
    session_factory, project_id = project_database
    mock_refresh_and_reporting(monkeypatch, session_factory)

    result = service.generate_project_report(project_id)

    assert result["tasks"][0]["assignee"] is None


def test_risk_severity_is_derived_from_numeric_score(
    project_database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect against exporting risk severity from an unrelated model label."""
    session_factory, project_id = project_database
    mock_refresh_and_reporting(monkeypatch, session_factory)

    result = service.generate_project_report(project_id)

    assert result["risks"][0]["score"] == 6
    assert result["risks"][0]["severity"] == "medium"


def test_unknown_project_raises(project_database, monkeypatch: pytest.MonkeyPatch) -> None:
    """Protect against returning a report for a nonexistent project ID."""
    session_factory, _ = project_database
    monkeypatch.setattr(service, "refresh_project", MagicMock(return_value={}))
    monkeypatch.setattr(service, "SessionLocal", MagicMock(return_value=session_factory()))

    with pytest.raises(ProjectNotFoundError, match="No project with id=999999"):
        service.generate_project_report(999999)
