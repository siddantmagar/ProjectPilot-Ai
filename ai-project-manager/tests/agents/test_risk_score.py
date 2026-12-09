from app.agents.risk_score import score_risk
from app.models.progress import TaskStatusEntry
from app.models.task import Task


def make_task(priority: str) -> Task:
    """Create a task with the requested priority for scoring tests."""
    return Task(
        title="Risk scoring task",
        description="Test risk scoring.",
        priority=priority,
        estimated_days=1,
        epic="Verification",
    )


def test_overdue_high_scores_nine() -> None:
    """Protect against severe overdue high-priority work being underscored."""
    task = make_task("high")
    status = TaskStatusEntry(task_title=task.title, status="in_progress", is_overdue=True)

    assert score_risk(task, status) == {
        "probability": 3,
        "impact": 3,
        "score": 9,
    }


def test_blocked_low_scores_three() -> None:
    """Protect against a blocked low-priority task receiving excessive impact weight."""
    task = make_task("low")
    status = TaskStatusEntry(task_title=task.title, status="blocked")

    assert score_risk(task, status) == {
        "probability": 3,
        "impact": 1,
        "score": 3,
    }


def test_high_todo_scores_six() -> None:
    task = make_task("high")
    status = TaskStatusEntry(
        task_title=task.title,
        status="todo",
        is_overdue=False,
    )

    assert score_risk(task, status) == {
        "probability": 2,
        "impact": 3,
        "score": 6,
    }
