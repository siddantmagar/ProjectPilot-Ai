from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import Base
from app.database.repositories import ProjectSnapshotRepository, RiskRegisterRepository
from app.models.health import HealthStatus
from app.models.progress import ProgressOutput


@pytest.fixture
def database_session(tmp_path: Path) -> Iterator[Session]:
    """Provide an isolated temporary SQLite database for each test."""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'test_project_snapshots.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def progress_output(
    total: int,
    completed: int,
    *,
    overdue: list[str] | None = None,
) -> ProgressOutput:
    """Build a progress snapshot with simple derived task counters."""
    overdue_titles = overdue or []
    return ProgressOutput(
        total_tasks=total,
        completed_tasks=completed,
        in_progress_tasks=total - completed,
        todo_tasks=0,
        blocked_tasks=0,
        completion_percent=completed / total * 100 if total else 0.0,
        overdue_task_titles=overdue_titles,
        blocked_task_titles=[],
    )


def test_add_and_latest_returns_snapshot(database_session: Session) -> None:
    """Protect against losing persisted progress or health values in snapshots."""
    repository = ProjectSnapshotRepository(database_session)
    progress = progress_output(4, 2, overdue=["Build API"])
    health = HealthStatus(status="yellow", explanation="One overdue task.")

    repository.add(17, progress, health)
    snapshot = repository.latest_for_project(17)

    assert snapshot is not None
    assert snapshot["project_id"] == 17
    assert snapshot["total_tasks"] == 4
    assert snapshot["completed_tasks"] == 2
    assert snapshot["in_progress_tasks"] == 2
    assert snapshot["overdue_count"] == 1
    assert snapshot["completion_percent"] == 50.0
    assert snapshot["health_status"] == "yellow"
    assert snapshot["health_explanation"] == "One overdue task."
    assert snapshot["created_at"]


def test_list_for_project_returns_newest_first(database_session: Session) -> None:
    """Protect against listing historical project snapshots in stale-first order."""
    repository = ProjectSnapshotRepository(database_session)
    health = HealthStatus(status="green", explanation="Healthy.")

    repository.add(17, progress_output(3, 1), health)
    repository.add(17, progress_output(5, 4), health)
    repository.add(23, progress_output(8, 2), health)

    snapshots = repository.list_for_project(17)

    assert len(snapshots) == 2
    assert snapshots[0]["total_tasks"] == 5
    assert snapshots[1]["total_tasks"] == 3
    assert snapshots[0]["created_at"] >= snapshots[1]["created_at"]


def test_delete_for_project_removes_only_that_project_risks(
    database_session: Session,
) -> None:
    """Protect against risk cleanup deleting another project's register rows."""
    repository = RiskRegisterRepository(database_session)
    risk = {
        "task_title": "Build API",
        "risk_level": "high",
        "probability": 3,
        "impact": 3,
        "score": 9,
        "reason": "Task is blocked.",
        "recommendation": "Unblock it.",
    }
    repository.add_many(17, [risk])
    other_project_risk = {**risk, "task_title": "Deploy app", "score": 4}
    repository.add_many(23, [other_project_risk])

    repository.delete_for_project(17)

    assert repository.list_for_project(17) == []
    remaining = repository.list_for_project(23)
    assert len(remaining) == 1
    assert remaining[0]["task_title"] == "Deploy app"
