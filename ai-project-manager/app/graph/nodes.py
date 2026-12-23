from app.graph.state import ProjectPilotState


def create_project_node(state: ProjectPilotState) -> dict:
    """Persist this planning run and return its project ID downstream."""
    from app.database.connection import SessionLocal
    from app.database.repositories import ProjectRepository
    import os

    project_key = os.getenv("JIRA_PROJECT_KEY")
    session = SessionLocal()
    try:
        repo = ProjectRepository(session)
        project_id = repo.create(
            jira_project_key=project_key,
            goal=state["goal"],
            deadline=state["deadline"],
            team_size=state["team_size"],
        )
        return {"project_id": project_id}
    finally:
        session.close()


def planner_node(state: ProjectPilotState) -> dict:
    """Run the planner agent and update planner output."""
    from app.agents.planner import run_planner_agent

    result = run_planner_agent(state["goal"], state["deadline"], state["team_size"])
    return {"planner_output": result}


def plan_approval_node(state: ProjectPilotState) -> dict:
    """Pause for human approval before creating Jira issues from the plan."""
    from langgraph.types import interrupt

    planner_output = state["planner_output"]
    proposed_payload = {
        "epics": planner_output.epics,
        "tasks": [
            {
                "title": task.title,
                "description": task.description,
                "priority": task.priority,
                "estimated_days": task.estimated_days,
                "epic": task.epic,
            }
            for task in planner_output.tasks
        ],
    }

    decision = interrupt(
        {
            "type": "plan_approval",
            "proposed_plan": proposed_payload,
        }
    )

    if decision["action"] == "modify":
        from app.models.task import PlannerOutput, Task

        edited_tasks = [Task(**task) for task in decision["edited_tasks"]]
        updated_planner_output = PlannerOutput(
            epics=planner_output.epics,
            tasks=edited_tasks,
        )
        return {
            "planner_output": updated_planner_output,
            "_approval_decision": decision,
            "_approval_payload": proposed_payload,
        }

    # Approve and reject decisions are routed after audit logging.
    return {"_approval_decision": decision, "_approval_payload": proposed_payload}


def audit_log_node(state: ProjectPilotState) -> dict:
    """Persist the human's approval decision to the audit log."""
    from app.database.connection import SessionLocal
    from app.database.repositories import AuditLogRepository
    import os

    project_key = os.getenv("JIRA_PROJECT_KEY")
    decision = state.get("_approval_decision")
    if decision is None:
        return {}

    session = SessionLocal()
    try:
        repo = AuditLogRepository(session)
        final_payload = None
        if decision["action"] == "approve":
            approval_payload = state.get("_approval_payload", {})
            final_payload = (
                approval_payload["proposed_plan"]
                if "proposed_plan" in approval_payload
                else approval_payload
            )
        elif decision["action"] == "modify":
            final_payload = {"tasks": decision["edited_tasks"]}

        repo.record_decision(
            project_key=project_key,
            decision_type="plan_approval",
            proposed_payload=state["_approval_payload"],
            human_decision=decision["action"],
            final_payload=final_payload,
            project_id=state.get("project_id"),
        )
        return {}
    finally:
        session.close()


def status_sync_node(state: ProjectPilotState) -> dict:
    """Replace stubbed statuses with real Jira status data and mapped states."""
    from app.integrations.jira.client import (
        JiraClientError,
        get_issue,
        search_issues_by_keys,
    )
    from app.integrations.jira.status_map import map_jira_status
    from app.models.progress import TaskStatusEntry
    import os

    project_key = os.getenv("JIRA_PROJECT_KEY")
    jira_issue_keys = state.get("jira_issue_keys") or {}
    jira_issue_ids = state.get("jira_issue_ids") or {}
    raw_issues = search_issues_by_keys(
        list(jira_issue_keys.values()),
        reconcile_issue_ids=list(jira_issue_ids.values()),
    )
    issue_by_key = {issue["key"]: issue for issue in raw_issues}

    statuses = []
    assignees = {}
    for task_title, issue_key in jira_issue_keys.items():
        issue = issue_by_key.get(issue_key)
        if issue is not None:
            status_name = issue["fields"]["status"]["name"]
            status_category = issue["fields"]["status"]["statusCategory"]["name"]
            internal_status = map_jira_status(
                project_key, status_name, status_category
            )
            is_overdue = bool(issue["fields"].get("flagged", False))
            assignee = issue["fields"].get("assignee")
            assignees[task_title] = (
                assignee.get("displayName") if assignee else None,
                assignee.get("accountId") if assignee else None,
            )
        else:
            try:
                issue_details = get_issue(issue_key)
            except JiraClientError as error:
                if error.status_code != 404:
                    raise
                status_name = None
                internal_status = "unknown"
                is_overdue = False
                assignees[task_title] = (None, None)
            else:
                status_name = issue_details.status
                internal_status = map_jira_status(project_key, status_name, "")
                is_overdue = False
                assignees[task_title] = (None, issue_details.assignee_account_id)

        statuses.append(
            TaskStatusEntry(
                task_title=task_title,
                status=internal_status,
                jira_status_name=status_name,
                is_overdue=is_overdue,
            )
        )

    return {"statuses": statuses, "assignees": assignees}


def assignment_node(state: ProjectPilotState) -> dict:
    """Run the Assignment Agent against persisted team and assign Jira issues."""
    from app.agents.assignment import (
        AssignmentValidationError,
        run_assignment_agent,
    )
    from app.integrations.jira.client import assign_issue, JiraClientError
    from app.database.connection import SessionLocal
    from app.database.repositories import TeamRepository
    from app.models.assignment import AssignmentOutput, TaskAssignment

    session = SessionLocal()
    try:
        team_repo = TeamRepository(session)
        team = team_repo.list_all()
        if not team:
            raise RuntimeError(
                "No team members found in the database — add at least "
                "one team member before running assignment."
            )

        assignment_warning = None
        tasks = state["planner_output"].tasks
        try:
            assignment_output = run_assignment_agent(tasks, team)
        except AssignmentValidationError:
            assignment_output = AssignmentOutput(
                assignments=[
                    TaskAssignment(
                        task_title=task.title,
                        recommended_assignee=None,
                        reason="Automatic assignment failed validation",
                    )
                    for task in tasks
                ]
            )
            project_id = state.get("project_id")
            assignment_warning = (
                "Automatic assignment failed validation for "
                f"project_id={project_id}. Recover assignments with: "
                f"python -m scripts.recover_assignments --project-id {project_id} --apply"
            )

        team_by_name = {member.name: member for member in team}
        jira_issue_keys = state.get("jira_issue_keys") or {}

        for assignment in assignment_output.assignments:
            if assignment.recommended_assignee is None:
                continue
            member = team_by_name.get(assignment.recommended_assignee)
            issue_key = jira_issue_keys.get(assignment.task_title)

            if member is None or not member.jira_account_id:
                continue
            if issue_key is None:
                continue

            try:
                assign_issue(issue_key, member.jira_account_id)
            except JiraClientError as error:
                raise RuntimeError(
                    f"Failed to assign Jira issue {issue_key} to "
                    f"{member.name}: {error}"
                ) from error

        return {
            "assignment_output": assignment_output,
            "assignment_warning": assignment_warning,
        }
    finally:
        session.close()


def progress_node(state: ProjectPilotState) -> dict:
    """Run the progress agent and update progress output."""
    from app.agents.progress import run_progress_agent

    result = run_progress_agent(state["planner_output"].tasks, state["statuses"])
    return {"progress_output": result}


def risk_node(state: ProjectPilotState) -> dict:
    """Run the risk agent and update risk output."""
    from app.agents.risk import run_risk_agent

    result = run_risk_agent(state["planner_output"].tasks, state["statuses"])
    return {"risk_output": result}


def risk_register_node(state: ProjectPilotState) -> dict:
    """Persist scored risk flags for this project and return the stored rows."""
    from app.agents.risk_score import score_risk
    from app.database.connection import SessionLocal
    from app.database.repositories import RiskRegisterRepository

    task_by_title = {task.title: task for task in state["planner_output"].tasks}
    status_by_title = {
        entry.task_title: entry for entry in (state.get("statuses") or [])
    }
    entries: list[dict] = []

    for risk in state["risk_output"].risks:
        task = task_by_title.get(risk.task_title)
        status_entry = status_by_title.get(risk.task_title)
        if task is None or status_entry is None:
            continue

        score = score_risk(task, status_entry)
        entries.append(
            {
                "task_title": risk.task_title,
                "risk_level": risk.risk_level,
                "reason": risk.reason,
                "recommendation": risk.recommendation,
                **score,
            }
        )

    if not entries:
        return {"risk_register": []}

    session = SessionLocal()
    try:
        repo = RiskRegisterRepository(session)
        repo.add_many(state.get("project_id"), entries)
        return {"risk_register": entries}
    finally:
        session.close()


def health_node(state, risk_register=None):
    from app.agents.health import compute_health

    return {
        "health_output": compute_health(
            state["progress_output"],
            state["risk_output"],
            risk_register if risk_register is not None else state.get("risk_register"),
        )
    }


def reporting_node(state: ProjectPilotState) -> dict:
    """Run the reporting agent and update report output."""
    from app.agents.reporting import run_reporting_agent

    result = run_reporting_agent(
        state["planner_output"],
        state["assignment_output"],
        state["progress_output"],
        state["risk_output"],
    )
    return {"report_output": result}


def jira_creation_node(state: ProjectPilotState) -> dict:
    """Create or reuse one real Jira issue for each Planner task idempotently."""
    from app.integrations.jira.client import JiraClientError, create_issue
    from app.database.connection import SessionLocal
    from app.database.repositories import ProjectTaskRepository, TaskJiraLinkRepository
    import os

    project_key = os.getenv("JIRA_PROJECT_KEY")
    session = SessionLocal()
    try:
        link_repo = TaskJiraLinkRepository(session)
        issue_keys: dict[str, str] = {}
        issue_ids: dict[str, str] = {}

        for task in state["planner_output"].tasks:
            existing_key = link_repo.get_issue_key(project_key, task.title)
            if existing_key:
                existing_id = link_repo.get_issue_id(project_key, task.title)
                issue_keys[task.title] = existing_key
                if existing_id is not None:
                    issue_ids[task.title] = existing_id
                continue

            try:
                response = create_issue(
                    summary=task.title,
                    description=task.description,
                    issue_type="Task",
                )
            except JiraClientError as error:
                raise RuntimeError(
                    f"Failed to create Jira issue for task '{task.title}' "
                    f"after creating {len(issue_keys)} of "
                    f"{len(state['planner_output'].tasks)} issues: {error}"
                ) from error

            link_repo.record_link(
                project_key,
                task.title,
                response.key,
                response.id,
                state.get("project_id"),
            )
            issue_keys[task.title] = response.key
            issue_ids[task.title] = response.id

        project_id = state.get("project_id")
        if project_id is not None:
            ProjectTaskRepository(session).upsert_many(
                project_id,
                [
                    {
                        "title": task.title,
                        "description": task.description,
                        "priority": task.priority,
                        "estimated_days": task.estimated_days,
                        "epic": task.epic,
                        "jira_issue_key": issue_keys.get(task.title),
                        "jira_issue_id": issue_ids.get(task.title),
                    }
                    for task in state["planner_output"].tasks
                ],
            )

        return {"jira_issue_keys": issue_keys, "jira_issue_ids": issue_ids}
    finally:
        session.close()
