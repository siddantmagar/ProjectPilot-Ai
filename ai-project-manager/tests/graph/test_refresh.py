import json
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import Base
from app.database.repositories import (
    ProjectRepository,
    ProjectSnapshotRepository,
    ProjectTaskRepository,
    RiskRegisterRepository,
)
from app.graph.refresh import refresh_project
from app.integrations.jira import client as jira_client


@pytest.fixture
def refresh_database() -> Iterator[tuple[sessionmaker, int]]:
    """Create an isolated project and linked tasks for refresh tests."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session: Session = session_factory()
    try:
        project_id = ProjectRepository(session).create(
            jira_project_key="AIPM",
            goal="Refresh test project",
            deadline="2 weeks",
            team_size=2,
        )
        ProjectTaskRepository(session).upsert_many(
            project_id,
            [
                {
                    "title": "Build API",
                    "description": "Create API endpoints.",
                    "priority": "high",
                    "estimated_days": 3,
                    "epic": "Backend",
                    "jira_issue_key": "AIPM-1",
                    "jira_issue_id": "1001",
                },
                {
                    "title": "Write tests",
                    "description": "Add automated tests.",
                    "priority": "low",
                    "estimated_days": 2,
                    "epic": "Quality",
                    "jira_issue_key": "AIPM-2",
                    "jira_issue_id": "1002",
                },
            ],
        )
        session.commit()
        yield session_factory, project_id
    finally:
        session.close()
        engine.dispose()


def mocked_jira_issues(with_assignees: bool = True) -> list[dict]:
    """Return current statuses and optionally assigned users for both Jira tasks."""
    return [
        {
            "key": "AIPM-1",
            "fields": {
                "status": {
                    "name": "To Do",
                    "statusCategory": {"name": "To Do"},
                },
                "flagged": False,
                "assignee": (
                    {"displayName": "Rahul", "accountId": "acct-rahul"}
                    if with_assignees
                    else None
                ),
            },
        },
        {
            "key": "AIPM-2",
            "fields": {
                "status": {
                    "name": "Done",
                    "statusCategory": {"name": "Done"},
                },
                "flagged": False,
                "assignee": (
                    {"displayName": "Priya", "accountId": "acct-priya"}
                    if with_assignees
                    else None
                ),
            },
        },
    ]


def patch_refresh_dependencies(monkeypatch: pytest.MonkeyPatch, session_factory):
    """Mock Jira search and risk LLM while using the real local repositories."""
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")
    monkeypatch.setattr(
        jira_client,
        "search_issues_by_keys",
        MagicMock(return_value=mocked_jira_issues()),
    )
    risk_response = SimpleNamespace(
        message=SimpleNamespace(
            content=json.dumps(
                {
                    "risks": [
                        {
                            "task_title": "Build API",
                            "risk_level": "high",
                            "reason": "High-priority work remains todo.",
                            "recommendation": "Start the API implementation.",
                        }
                    ]
                }
            )
        )
    )
    monkeypatch.setattr("app.agents.risk.chat", MagicMock(return_value=risk_response))
    monkeypatch.setattr("app.graph.refresh.SessionLocal", session_factory)
    monkeypatch.setattr("app.database.connection.SessionLocal", session_factory)


def test_refresh_writes_snapshot_with_correct_counts(
    refresh_database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect against refresh snapshots storing stale or incorrect progress counts."""
    session_factory, project_id = refresh_database
    patch_refresh_dependencies(monkeypatch, session_factory)

    result = refresh_project(project_id)

    assert result["snapshot"]["project_id"] == project_id
    assert result["snapshot"]["total_tasks"] == 2
    assert result["snapshot"]["completed_tasks"] == 1
    assert result["snapshot"]["in_progress_tasks"] == 0
    assert result["snapshot"]["blocked_tasks"] == 0
    assert result["snapshot"]["overdue_count"] == 0
    assert result["snapshot"]["completion_percent"] == 50.0
    assert result["health"].status == "yellow"

    session = session_factory()
    try:
        tasks = ProjectTaskRepository(session).list_for_project(project_id)
        assert len(tasks) == 2
        assert all(task["last_status"] for task in tasks)
        assert all(task["last_synced_at"] for task in tasks)
        assert {task["last_status"] for task in tasks} == {"todo", "done"}
        build_api = next(task for task in tasks if task["title"] == "Build API")
        assert build_api["last_assignee"] == "Rahul"
        assert build_api["last_assignee_account_id"] == "acct-rahul"
    finally:
        session.close()


def test_two_refreshes_leave_one_current_risk_register_set(
    refresh_database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect against repeat refreshes accumulating duplicate risk rows."""
    session_factory, project_id = refresh_database
    patch_refresh_dependencies(monkeypatch, session_factory)

    first = refresh_project(project_id)
    second = refresh_project(project_id)

    session = session_factory()
    try:
        stored = RiskRegisterRepository(session).list_for_project(project_id)
        assert len(first["register"]) == 1
        assert len(second["register"]) == 1
        assert len(stored) == 1
        assert stored[0]["task_title"] == "Build API"
    finally:
        session.close()


def test_no_tasks_raises_without_writing_snapshot_or_register(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect against empty refreshes writing misleading project history."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = session_factory()
    try:
        project_id = ProjectRepository(session).create("AIPM", "Empty project", "2 weeks", 1)
    finally:
        session.close()

    monkeypatch.setattr("app.graph.refresh.SessionLocal", session_factory)
    monkeypatch.setattr("app.database.connection.SessionLocal", session_factory)
    with pytest.raises(ValueError, match="no Jira-linked tasks"):
        refresh_project(project_id)

    check_session = session_factory()
    try:
        assert ProjectSnapshotRepository(check_session).latest_for_project(project_id) is None
        assert RiskRegisterRepository(check_session).list_for_project(project_id) == []
    finally:
        check_session.close()
        engine.dispose()


def test_refresh_never_calls_jira_write_functions(
    refresh_database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect refresh from creating or assigning Jira issues."""
    session_factory, project_id = refresh_database
    patch_refresh_dependencies(monkeypatch, session_factory)
    mock_create_issue = MagicMock()
    mock_assign_issue = MagicMock()
    monkeypatch.setattr(jira_client, "create_issue", mock_create_issue)
    monkeypatch.setattr(jira_client, "assign_issue", mock_assign_issue)

    refresh_project(project_id)

    mock_create_issue.assert_not_called()
    mock_assign_issue.assert_not_called()


def test_later_refresh_clears_assignee_when_jira_unassigns_task(
    refresh_database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect against stale assignee metadata after Jira unassigns a task."""
    session_factory, project_id = refresh_database
    patch_refresh_dependencies(monkeypatch, session_factory)

    refresh_project(project_id)
    monkeypatch.setattr(
        jira_client,
        "search_issues_by_keys",
        MagicMock(return_value=mocked_jira_issues(with_assignees=False)),
    )
    refresh_project(project_id)

    session = session_factory()
    try:
        tasks = ProjectTaskRepository(session).list_for_project(project_id)
        build_api = next(task for task in tasks if task["title"] == "Build API")
        assert build_api["last_assignee"] is None
        assert build_api["last_assignee_account_id"] is None
    finally:
        session.close()
