"""Tests for deterministic risk scoring and risk-register persistence."""

from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import Base
from app.database.models import RiskRegisterORM
from app.database.repositories import RiskRegisterRepository
from app.graph.nodes import risk_register_node
from app.models.progress import TaskStatusEntry
from app.models.risk import RiskFlag, RiskOutput
from app.models.task import PlannerOutput, Task


@pytest.fixture
def database_session() -> Iterator[Session]:
    """Provide an isolated in-memory SQLite session for each node test."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def planner_output() -> PlannerOutput:
    """Create one high-priority task to exercise the deterministic scorer."""
    return PlannerOutput(
        epics=["Verification"],
        tasks=[
            Task(
                title="Build API",
                description="Create API endpoints.",
                priority="high",
                estimated_days=3,
                epic="Verification",
            )
        ],
    )


def patch_session(database_session: Session):
    """Patch the node-local session factory to use the isolated test database."""
    return patch(
        "app.database.connection.SessionLocal",
        MagicMock(return_value=database_session),
    )


def test_flagged_task_is_scored_and_persisted(database_session: Session) -> None:
    """Protect the risk register from losing scored fields between node and database."""
    state = {
        "project_id": 42,
        "planner_output": planner_output(),
        "statuses": [
            TaskStatusEntry(
                task_title="Build API",
                status="blocked",
                is_overdue=True,
            )
        ],
        "risk_output": RiskOutput(
            risks=[
                RiskFlag(
                    task_title="Build API",
                    risk_level="high",
                    reason="The task is blocked and overdue.",
                    recommendation="Escalate the blocker.",
                )
            ]
        ),
    }

    with patch_session(database_session):
        result = risk_register_node(state)

    expected_score = {"probability": 3, "impact": 3, "score": 9}
    assert result["risk_register"][0] == {
        "task_title": "Build API",
        "risk_level": "high",
        "reason": "The task is blocked and overdue.",
        "recommendation": "Escalate the blocker.",
        **expected_score,
    }
    persisted = RiskRegisterRepository(database_session).list_for_project(42)
    assert len(persisted) == 1
    assert persisted[0]["project_id"] == 42
    assert persisted[0]["task_title"] == "Build API"
    assert persisted[0]["risk_level"] == "high"
    assert persisted[0]["probability"] == result["risk_register"][0]["probability"]
    assert persisted[0]["impact"] == result["risk_register"][0]["impact"]
    assert persisted[0]["score"] == result["risk_register"][0]["score"]


def test_empty_risks_returns_empty_without_writing(database_session: Session) -> None:
    """Protect healthy projects from creating empty or placeholder risk rows."""
    state = {
        "project_id": 42,
        "planner_output": planner_output(),
        "statuses": [TaskStatusEntry(task_title="Build API", status="in_progress")],
        "risk_output": RiskOutput(risks=[]),
    }

    with patch_session(database_session):
        result = risk_register_node(state)

    assert result == {"risk_register": []}
    assert database_session.query(RiskRegisterORM).count() == 0


def test_risk_persists_without_project_id(database_session: Session) -> None:
    """Protect nullable project IDs for risk rows emitted outside a stored run."""
    state = {
        "planner_output": planner_output(),
        "statuses": [
            TaskStatusEntry(
                task_title="Build API",
                status="blocked",
                is_overdue=True,
            )
        ],
        "risk_output": RiskOutput(
            risks=[
                RiskFlag(
                    task_title="Build API",
                    risk_level="high",
                    reason="The task is blocked and overdue.",
                    recommendation="Escalate the blocker.",
                )
            ]
        ),
    }

    with patch_session(database_session):
        result = risk_register_node(state)

    persisted = database_session.query(RiskRegisterORM).one()
    assert result["risk_register"]
    assert persisted.project_id is None
    assert persisted.task_title == "Build API"
