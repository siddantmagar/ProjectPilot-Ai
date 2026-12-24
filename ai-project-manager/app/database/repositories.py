"""Database repositories enforce the translation boundary for team members.

Nothing outside ``app/database/`` should import ``TeamMemberORM`` or SQLAlchemy
session objects directly.
"""

import json

from sqlalchemy.orm import Session

from app.database.models import (
	AuditLogORM,
	ProjectORM,
	ProjectSnapshotORM,
	ProjectTaskORM,
	RiskRegisterORM,
	TaskJiraLinkORM,
	TeamMemberORM,
)
from app.models.team import TeamMember


class TeamMemberNotFoundError(Exception):
	"""Raised when a lookup finds no matching team member."""


class DuplicateJiraAccountError(Exception):
	"""Raised when adding a team member whose jira_account_id already exists."""


class TeamRepository:
	"""Persist and retrieve team members across the Pydantic/ORM boundary."""

	def __init__(self, session: Session) -> None:
		self._session = session

	def add(
		self,
		name: str,
		jira_account_id: str,
		weekly_capacity_hours: int,
		skills: dict[str, str],
		email: str | None = None,
	) -> TeamMember:
		"""Insert a team member, rejecting duplicate Jira account IDs."""
		existing = self._session.query(TeamMemberORM).filter_by(
			jira_account_id=jira_account_id
		).first()
		if existing is not None:
			raise DuplicateJiraAccountError(
				f"A team member with jira_account_id={jira_account_id} already exists"
			)
		row = TeamMemberORM(
			name=name,
			jira_account_id=jira_account_id,
			email=email,
			weekly_capacity_hours=weekly_capacity_hours,
			skills_json=json.dumps(skills),
		)
		self._session.add(row)
		self._session.commit()
		self._session.refresh(row)
		return self._to_pydantic(row)

	def get_by_jira_account_id(self, jira_account_id: str) -> TeamMember:
		"""Return a team member or raise TeamMemberNotFoundError if absent."""
		row = self._session.query(TeamMemberORM).filter_by(
			jira_account_id=jira_account_id
		).first()
		if row is None:
			raise TeamMemberNotFoundError(
				f"No team member with jira_account_id={jira_account_id}"
			)
		return self._to_pydantic(row)


	def update_profile(
		self, jira_account_id: str, skills: dict[str, str], weekly_capacity_hours: int
	) -> TeamMember:
		"""Replace a member's skills and weekly capacity."""
		row = self._session.query(TeamMemberORM).filter_by(
			jira_account_id=jira_account_id
		).first()
		if row is None:
			raise TeamMemberNotFoundError(
				f"No team member with jira_account_id={jira_account_id}"
			)
		row.skills_json = json.dumps(skills)
		row.weekly_capacity_hours = weekly_capacity_hours
		self._session.commit()
		self._session.refresh(row)
		return self._to_pydantic(row)

	

	def list_all(self) -> list[TeamMember]:
		"""Return all persisted team members as Pydantic models."""
		rows = self._session.query(TeamMemberORM).all()
		return [self._to_pydantic(row) for row in rows]

	def _to_pydantic(self, row: TeamMemberORM) -> TeamMember:
		"""Convert one ORM row into the Pydantic TeamMember used by agents."""
		return TeamMember(
			name=row.name,
			skills=json.loads(row.skills_json),
			jira_account_id=row.jira_account_id,
			email=row.email,
			weekly_capacity_hours=row.weekly_capacity_hours,
		)


class TaskJiraLinkRepository:
	"""Persist task-title-to-Jira-issue-key links across graph runs."""

	def __init__(self, session: Session) -> None:
		self._session = session

	def get_issue_key(self, project_key: str, task_title: str) -> str | None:
		"""Return the existing Jira issue key for this project task, if any."""
		row = self._session.query(TaskJiraLinkORM).filter_by(
			project_key=project_key,
			task_title=task_title,
		).first()
		return row.jira_issue_key if row else None

	def get_issue_id(self, project_key: str, task_title: str) -> str | None:
		"""Return the existing Jira issue ID for this project task, if any."""
		row = self._session.query(TaskJiraLinkORM).filter_by(
			project_key=project_key,
			task_title=task_title,
		).first()
		return row.jira_issue_id if row else None

	def record_link(
		self,
		project_key: str,
		task_title: str,
		jira_issue_key: str,
		jira_issue_id: str,
		project_id: int | None = None,
	) -> None:
		"""Store a task-to-issue link after the caller's duplicate pre-check."""
		row = TaskJiraLinkORM(
			project_key=project_key,
			task_title=task_title,
			jira_issue_key=jira_issue_key,
			jira_issue_id=jira_issue_id,
			project_id=project_id,
		)
		self._session.add(row)
		self._session.commit()

	def list_for_project(self, project_id: int) -> list[dict]:
		"""Return all task-Jira links recorded for a project ID."""
		rows = self._session.query(TaskJiraLinkORM).filter_by(
			project_id=project_id
		).all()
		return [
			{
				"task_title": row.task_title,
				"jira_issue_key": row.jira_issue_key,
				"project_id": row.project_id,
			}
			for row in rows
		]

class ProjectTaskRepository:
	"""Persist Planner task details and Jira links for each project run."""

	def __init__(self, session: Session) -> None:
		self._session = session

	def upsert_many(self, project_id: int, rows: list[dict]) -> None:
		"""Insert or update project tasks keyed by ``(project_id, title)``."""
		for values in rows:
			row = self._session.query(ProjectTaskORM).filter_by(
				project_id=project_id,
				title=values["title"],
			).first()
			if row is None:
				row = ProjectTaskORM(project_id=project_id, **values)
				self._session.add(row)
			else:
				for field in (
					"description",
					"priority",
					"estimated_days",
					"epic",
					"jira_issue_key",
					"jira_issue_id",
				):
					setattr(row, field, values[field])
		self._session.commit()

	def list_for_project(self, project_id: int) -> list[dict]:
		"""Return project task details and Jira links in insertion order."""
		rows = self._session.query(ProjectTaskORM).filter_by(
			project_id=project_id
		).order_by(ProjectTaskORM.id).all()
		return [
			{
				"project_id": row.project_id,
				"title": row.title,
				"description": row.description,
				"priority": row.priority,
				"estimated_days": row.estimated_days,
				"epic": row.epic,
				"jira_issue_key": row.jira_issue_key,
				"jira_issue_id": row.jira_issue_id,
				"last_status": row.last_status,
				"last_jira_status": row.last_jira_status,
				"last_synced_at": row.last_synced_at,
				"last_assignee": row.last_assignee,
				"last_assignee_account_id": row.last_assignee_account_id,
			}
			for row in rows
		]

	def update_statuses(
		self,
		project_id: int,
		statuses: list,
		assignees: dict[str, tuple[str | None, str | None]] | None = None,
	) -> None:
		"""Update saved task status details from the latest Jira sync."""
		from datetime import datetime, timezone

		synced_at = datetime.now(timezone.utc).isoformat()
		for status in statuses:
			row = self._session.query(ProjectTaskORM).filter_by(
				project_id=project_id,
				title=status.task_title,
			).first()
			if row is None:
				continue
			row.last_status = status.status
			row.last_jira_status = status.jira_status_name
			row.last_synced_at = synced_at
			if assignees is not None:
				row.last_assignee, row.last_assignee_account_id = assignees.get(
					status.task_title, (None, None)
				)
		self._session.commit()


class RiskRegisterRepository:
	"""Persist and retrieve scored project risks."""

	def __init__(self, session: Session) -> None:
		self._session = session

	def add_many(self, project_id: int, entries: list[dict]) -> None:
		"""Insert risk register entries with UTC ISO timestamps."""
		from datetime import datetime, timezone

		created_at = datetime.now(timezone.utc).isoformat()
		rows = [
			RiskRegisterORM(
				project_id=project_id,
				task_title=entry["task_title"],
				risk_level=entry["risk_level"],
				probability=entry["probability"],
				impact=entry["impact"],
				score=entry["score"],
				reason=entry["reason"],
				recommendation=entry["recommendation"],
				created_at=created_at,
			)
			for entry in entries
		]
		self._session.add_all(rows)
		self._session.commit()

	def list_for_project(self, project_id: int) -> list[dict]:
		"""Return project risks ordered from highest score to lowest."""
		rows = self._session.query(RiskRegisterORM).filter_by(
			project_id=project_id
		).order_by(RiskRegisterORM.score.desc()).all()
		return [
			{
				"project_id": row.project_id,
				"task_title": row.task_title,
				"risk_level": row.risk_level,
				"probability": row.probability,
				"impact": row.impact,
				"score": row.score,
				"reason": row.reason,
				"recommendation": row.recommendation,
				"created_at": row.created_at,
			}
			for row in rows
		]

	def delete_for_project(self, project_id: int) -> None:
		"""Delete risk register entries belonging only to this project."""
		self._session.query(RiskRegisterORM).filter_by(
			project_id=project_id
		).delete(synchronize_session=False)
		self._session.commit()


class AuditLogRepository:
	"""Persist human decisions on AI-proposed actions."""

	def __init__(self, session: Session) -> None:
		self._session = session

	def record_decision(
		self,
		project_key: str,
		decision_type: str,
		proposed_payload: dict,
		human_decision: str,
		final_payload: dict | None,
		project_id: int | None = None,
	) -> None:
		"""Record one AI recommendation and its human decision."""
		from datetime import datetime, timezone

		row = AuditLogORM(
			project_key=project_key,
			decision_type=decision_type,
			proposed_payload_json=json.dumps(proposed_payload),
			human_decision=human_decision,
			final_payload_json=json.dumps(final_payload) if final_payload else None,
			project_id=project_id,
			created_at=datetime.now(timezone.utc).isoformat(),
		)
		self._session.add(row)
		self._session.commit()

	def list_for_project(self, project_key: str) -> list[dict]:
		"""Return chronological audit decisions for one project."""
		rows = self._session.query(AuditLogORM).filter_by(
			project_key=project_key
		).order_by(AuditLogORM.created_at).all()
		return [
			{
				"decision_type": row.decision_type,
				"human_decision": row.human_decision,
				"created_at": row.created_at,
				"proposed_payload": json.loads(row.proposed_payload_json),
				"final_payload": (
					json.loads(row.final_payload_json)
					if row.final_payload_json
					else None
				),
			}
			for row in rows
		]

	def list_for_project_id(self, project_id: int) -> list[dict]:
		"""Return chronological audit decisions for a project ID."""
		rows = self._session.query(AuditLogORM).filter_by(
			project_id=project_id
		).order_by(AuditLogORM.created_at).all()
		return [
			{
				"decision_type": row.decision_type,
				"human_decision": row.human_decision,
				"created_at": row.created_at,
				"proposed_payload": json.loads(row.proposed_payload_json),
				"final_payload": (
					json.loads(row.final_payload_json)
					if row.final_payload_json
					else None
				),
			}
			for row in rows
		]


class ProjectNotFoundError(Exception):
	"""Raised when a lookup finds no matching project."""


class ProjectRepository:
	"""Persist and retrieve Project rows, one row per planning run."""

	def __init__(self, session: Session) -> None:
		self._session = session

	def create(
		self,
		jira_project_key: str,
		goal: str,
		deadline: str,
		team_size: int,
	) -> int:
		"""Insert a new project row and return its ID."""
		from datetime import datetime, timezone

		row = ProjectORM(
			jira_project_key=jira_project_key,
			goal=goal,
			deadline=deadline,
			team_size=team_size,
			created_at=datetime.now(timezone.utc).isoformat(),
		)
		self._session.add(row)
		self._session.commit()
		self._session.refresh(row)
		return row.id

	def get_by_id(self, project_id: int) -> dict:
		"""Return a project's fields or raise ProjectNotFoundError."""
		row = self._session.query(ProjectORM).filter_by(id=project_id).first()
		if row is None:
			raise ProjectNotFoundError(f"No project with id={project_id}")
		return {
			"id": row.id,
			"jira_project_key": row.jira_project_key,
			"goal": row.goal,
			"deadline": row.deadline,
			"team_size": row.team_size,
			"created_at": row.created_at,
		}

	def list_all(self) -> list[dict]:
		"""Return all projects, newest first."""
		rows = self._session.query(ProjectORM).order_by(ProjectORM.created_at.desc()).all()
		return [
			{
				"id": row.id,
				"jira_project_key": row.jira_project_key,
				"goal": row.goal,
				"deadline": row.deadline,
				"team_size": row.team_size,
				"created_at": row.created_at,
			}
			for row in rows
		]


class ProjectSnapshotRepository:
	"""Persist and retrieve point-in-time project progress and health snapshots."""

	def __init__(self, session: Session) -> None:
		self._session = session

	def add(self, project_id: int, progress_output, health_output) -> None:
		"""Persist a snapshot using progress and health outputs."""
		from datetime import datetime, timezone

		row = ProjectSnapshotORM(
			project_id=project_id,
			created_at=datetime.now(timezone.utc).isoformat(),
			total_tasks=progress_output.total_tasks,
			completed_tasks=progress_output.completed_tasks,
			in_progress_tasks=progress_output.in_progress_tasks,
			blocked_tasks=progress_output.blocked_tasks,
			overdue_count=len(progress_output.overdue_task_titles),
			completion_percent=progress_output.completion_percent,
			health_status=health_output.status,
			health_explanation=health_output.explanation,
		)
		self._session.add(row)
		self._session.commit()
		self._session.refresh(row)

	def latest_for_project(self, project_id: int) -> dict | None:
		"""Return the newest snapshot for a project, or None when absent."""
		row = (
			self._session.query(ProjectSnapshotORM)
			.filter_by(project_id=project_id)
			.order_by(ProjectSnapshotORM.created_at.desc(), ProjectSnapshotORM.id.desc())
			.first()
		)
		return self._to_dict(row) if row is not None else None

	def list_for_project(self, project_id: int) -> list[dict]:
		"""Return all project snapshots newest first."""
		rows = (
			self._session.query(ProjectSnapshotORM)
			.filter_by(project_id=project_id)
			.order_by(ProjectSnapshotORM.created_at.desc(), ProjectSnapshotORM.id.desc())
			.all()
		)
		return [self._to_dict(row) for row in rows]

	@staticmethod
	def _to_dict(row: ProjectSnapshotORM) -> dict:
		return {
			"id": row.id,
			"project_id": row.project_id,
			"created_at": row.created_at,
			"total_tasks": row.total_tasks,
			"completed_tasks": row.completed_tasks,
			"in_progress_tasks": row.in_progress_tasks,
			"blocked_tasks": row.blocked_tasks,
			"overdue_count": row.overdue_count,
			"completion_percent": row.completion_percent,
			"health_status": row.health_status,
			"health_explanation": row.health_explanation,
		}
	