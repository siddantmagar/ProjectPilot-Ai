"""Application service for generating persisted project reports."""

from datetime import datetime, timezone

from app.agents.reporting import run_reporting_agent
from app.agents.risk_score import severity_band
from app.database.connection import SessionLocal
from app.database.repositories import ProjectRepository, ProjectTaskRepository
from app.graph.refresh import refresh_project
from app.models.assignment import AssignmentOutput, TaskAssignment
from app.models.risk import RiskOutput
from app.models.task import PlannerOutput, Task


def generate_project_report(project_id: int) -> dict:
    """Refresh a project and build the export-ready report payload."""
    summary = refresh_project(project_id)

    session = SessionLocal()
    try:
        project = ProjectRepository(session).get_by_id(project_id)
        task_rows = ProjectTaskRepository(session).list_for_project(project_id)
    finally:
        session.close()

    tasks = [
        Task(
            title=row["title"],
            description=row["description"],
            priority=row["priority"],
            estimated_days=row["estimated_days"],
            epic=row["epic"],
        )
        for row in task_rows
    ]
    epics = list(dict.fromkeys(task.epic for task in tasks))
    planner_output = PlannerOutput(epics=epics, tasks=tasks)
    assignment_output = AssignmentOutput(
        assignments=[
            TaskAssignment(
                task_title=row["title"],
                recommended_assignee=row.get("last_assignee") or None,
                reason=(
                    "Current Jira assignee"
                    if row.get("last_assignee")
                    else "Unassigned in Jira"
                ),
            )
            for row in task_rows
        ]
    )
    risk_output = RiskOutput(risks=summary["risks"])
    report = run_reporting_agent(
        planner_output,
        assignment_output,
        summary["progress"],
        risk_output,
    )

    progress_output = summary["progress"]
    risk_count = len(summary["register"])
    risk_label = "risk" if risk_count == 1 else "risks"
    numeric_summary = (
        f"{progress_output.completed_tasks} of {progress_output.total_tasks} tasks "
        f"complete ({progress_output.completion_percent:.1f}%); "
        f"{progress_output.blocked_tasks} blocked; "
        f"{len(progress_output.overdue_task_titles)} overdue; "
        f"{risk_count} {risk_label} identified."
    )
    health_status = summary["health"].status
    health_explanation = summary["health"].explanation
    expected_prefix = f"{health_status}:"
    if health_explanation.casefold().startswith(expected_prefix.casefold()):
        health_explanation = health_explanation[len(expected_prefix):].strip()

    return {
        "project": {
            "goal": project["goal"],
            "deadline": project["deadline"],
            "created_at": project["created_at"],
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "health": {
            "status": health_status,
            "explanation": health_explanation,
        },
        "progress": {
            "total": progress_output.total_tasks,
            "completed": progress_output.completed_tasks,
            "in_progress": progress_output.in_progress_tasks,
            "blocked": progress_output.blocked_tasks,
            "overdue": len(progress_output.overdue_task_titles),
            "completion_percent": progress_output.completion_percent,
        },
        "tasks": [
            {
                "title": row["title"],
                "status": row.get("last_jira_status")
                or row.get("last_status")
                or "Unknown",
                "assignee": row.get("last_assignee") or None,
                "priority": row["priority"],
                "jira_key": row.get("jira_issue_key"),
            }
            for row in task_rows
        ],
        "risks": [
            {
                "task_title": risk["task_title"],
                "score": risk["score"],
                "severity": severity_band(risk["score"]),
                "reason": risk["reason"],
                "recommendation": risk["recommendation"],
            }
            for risk in summary["register"]
        ],
        "summary": f"{numeric_summary} {report.summary}".strip(),
        "recommendations": report.recommendations,
    }
