"""Refresh persisted project status, risks, health, and snapshot data."""

from app.database.connection import SessionLocal
from app.database.repositories import (
    ProjectSnapshotRepository,
    ProjectTaskRepository,
    RiskRegisterRepository,
)
from app.graph.nodes import (
    health_node,
    progress_node,
    risk_node,
    risk_register_node,
    status_sync_node,
)
from app.models.task import PlannerOutput, Task


def refresh_project(project_id: int) -> dict:
    """Refresh a project's linked Jira tasks and persist current analytics."""
    session = SessionLocal()
    try:
        project_tasks = ProjectTaskRepository(session).list_for_project(project_id)
    finally:
        session.close()

    linked_tasks = [row for row in project_tasks if row.get("jira_issue_key")]
    if not linked_tasks:
        raise ValueError(f"Project {project_id} has no Jira-linked tasks to refresh")

    tasks = [
        Task(
            title=row["title"],
            description=row["description"],
            priority=row["priority"],
            estimated_days=row["estimated_days"],
            epic=row["epic"],
        )
        for row in linked_tasks
    ]
    planner_output = PlannerOutput(
        epics=list(dict.fromkeys(task.epic for task in tasks)),
        tasks=tasks,
    )
    state = {
        "planner_output": planner_output,
        "jira_issue_keys": {
            row["title"]: row["jira_issue_key"] for row in linked_tasks
        },
        "jira_issue_ids": {
            row["title"]: row["jira_issue_id"]
            for row in linked_tasks
            if row.get("jira_issue_id")
        },
        "project_id": project_id,
    }

    state.update(status_sync_node(state))
    session = SessionLocal()
    try:
        ProjectTaskRepository(session).update_statuses(
            project_id,
            state["statuses"],
            state["assignees"],
        )
    finally:
        session.close()

    for node in (progress_node, risk_node):
        state.update(node(state))

    session = SessionLocal()
    try:
        RiskRegisterRepository(session).delete_for_project(project_id)
    finally:
        session.close()

    state.update(risk_register_node(state))
    state.update(health_node(state, state.get("risk_register")))

    session = SessionLocal()
    try:
        snapshots = ProjectSnapshotRepository(session)
        snapshots.add(project_id, state["progress_output"], state["health_output"])
        snapshot = snapshots.latest_for_project(project_id)
    finally:
        session.close()

    return {
        "progress": state["progress_output"],
        "risks": state["risk_output"].risks,
        "register": state["risk_register"],
        "health": state["health_output"],
        "snapshot": snapshot,
    }
