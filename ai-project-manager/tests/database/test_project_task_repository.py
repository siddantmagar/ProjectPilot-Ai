"""Tests for project task persistence and upsert behavior."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import Base
from app.database.repositories import ProjectTaskRepository


@pytest.fixture
def repository(tmp_path: Path) -> Iterator[ProjectTaskRepository]:
    """Provide an isolated ProjectTaskRepository backed by temporary SQLite."""
    database_path = tmp_path / "test_project_task_repository.db"
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session: Session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )()
    try:
        yield ProjectTaskRepository(session)
    finally:
        session.close()
        engine.dispose()


def test_upserting_project_task_twice_updates_without_duplicate(
    repository: ProjectTaskRepository,
) -> None:
    """Protect repeated project persistence from duplicating a task row."""
    repository.upsert_many(
        17,
        [
            {
                "title": "Build API",
                "description": "Initial description",
                "priority": "high",
                "estimated_days": 3,
                "epic": "Backend",
                "jira_issue_key": "AIPM-100",
                "jira_issue_id": "100",
            }
        ],
    )
    repository.upsert_many(
        17,
        [
            {
                "title": "Build API",
                "description": "Updated description",
                "priority": "medium",
                "estimated_days": 5,
                "epic": "Platform",
                "jira_issue_key": "AIPM-200",
                "jira_issue_id": "200",
            }
        ],
    )

    rows = repository.list_for_project(17)

    assert len(rows) == 1
    assert rows[0] == {
        "project_id": 17,
        "title": "Build API",
        "description": "Updated description",
        "priority": "medium",
        "estimated_days": 5,
        "epic": "Platform",
        "jira_issue_key": "AIPM-200",
        "jira_issue_id": "200",
        "last_status": None,
        "last_jira_status": None,
        "last_synced_at": None,
        "last_assignee": None,
        "last_assignee_account_id": None,
    }
