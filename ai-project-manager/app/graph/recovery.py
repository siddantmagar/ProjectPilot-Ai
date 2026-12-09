"""Recover Jira assignments from the latest approved project plan."""

from app.agents.assignment import run_assignment_agent
from app.database.connection import SessionLocal
from app.database.repositories import (
	AuditLogRepository,
	TaskJiraLinkRepository,
	TeamRepository,
)
from app.integrations.jira.client import JiraClientError, assign_issue, get_issue
from app.models.task import Task


class RecoveryError(Exception):
	"""Raised when assignment recovery lacks an approved plan or team roster."""


def recover_assignments(project_id: int, apply: bool = False) -> dict:
	"""Reconcile linked Jira issues with assignments from the approved plan.

	By default, this is a dry run: the returned ``would_assign`` map reports
	proposed assignments without changing Jira.
	"""
	session = SessionLocal()
	try:
		audit_entries = AuditLogRepository(session).list_for_project_id(project_id)
		approved_entries = [
			entry
			for entry in audit_entries
			if entry["decision_type"] == "plan_approval"
			and entry["human_decision"] in {"approve", "modify"}
		]
		if not approved_entries:
			raise RecoveryError(
				f"No approved or modified plan found for project_id={project_id}"
			)

		final_payload = approved_entries[-1].get("final_payload")
		if not isinstance(final_payload, dict) or not isinstance(
			final_payload.get("tasks"), list
		):
			raise RecoveryError(
				f"Latest approved plan for project_id={project_id} has no task list"
			)
		try:
			tasks = [Task.model_validate(task) for task in final_payload["tasks"]]
		except (TypeError, ValueError) as error:
			raise RecoveryError(
				f"Latest approved plan for project_id={project_id} has invalid tasks: {error}"
			) from error

		links = TaskJiraLinkRepository(session).list_for_project(project_id)
		issue_key_by_title = {
			link["task_title"]: link["jira_issue_key"] for link in links
		}
		linked_tasks = [task for task in tasks if task.title in issue_key_by_title]

		result = {
			"assigned": {},
			"would_assign": {},
			"unassigned": {},
			"skipped_already_assigned": [],
			"errors": {},
		}
		remaining_tasks = []
		for task in linked_tasks:
			issue_key = issue_key_by_title[task.title]
			issue = get_issue(issue_key)
			if issue.assignee_account_id:
				result["skipped_already_assigned"].append(issue_key)
				continue
			remaining_tasks.append(task)

		team = TeamRepository(session).list_all()
		if not team:
			raise RecoveryError("No team members found; cannot recover assignments")

		if not remaining_tasks:
			return result

		assignment_output = run_assignment_agent(remaining_tasks, team)
		team_by_name = {member.name: member for member in team}
		for assignment in assignment_output.assignments:
			issue_key = issue_key_by_title[assignment.task_title]
			if assignment.recommended_assignee is None:
				result["unassigned"][issue_key] = assignment.reason
				continue

			member = team_by_name.get(assignment.recommended_assignee)
			if member is None:
				result["errors"][issue_key] = (
					"Assignment agent returned an unknown team member: "
					f"{assignment.recommended_assignee}"
				)
				continue
			if not member.jira_account_id:
				result["errors"][issue_key] = (
					f"Team member {member.name!r} has no jira_account_id"
				)
				continue

			if not apply:
				result["would_assign"][issue_key] = member.name
				continue
			try:
				assign_issue(issue_key, member.jira_account_id)
			except JiraClientError as error:
				result["errors"][issue_key] = str(error)
				continue
			result["assigned"][issue_key] = member.name

		return result
	finally:
		session.close()
