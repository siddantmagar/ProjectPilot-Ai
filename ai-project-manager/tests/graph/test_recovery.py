"""Tests for recovery of Jira assignments from approved plans."""

from unittest.mock import MagicMock

import pytest

from app.graph import recovery
from app.integrations.jira.client import JiraClientError
from app.models.assignment import AssignmentOutput, TaskAssignment
from app.models.task import Task
from app.models.team import TeamMember


def make_task(title: str) -> Task:
    """Create a task suitable for a persisted approved plan."""
    return Task(
        title=title,
        description=f"Implement {title}",
        priority="high",
        estimated_days=3,
        epic="Recovery",
    )


def approved_entry(tasks: list[Task], decision: str = "approve") -> dict:
    """Build an audit entry containing one approved final plan."""
    return {
        "decision_type": "plan_approval",
        "human_decision": decision,
        "final_payload": {"tasks": [task.model_dump() for task in tasks]},
    }


def patch_dependencies(monkeypatch, audit_entries, links, team):
    """Patch persistence boundaries while preserving recovery orchestration."""
    session = MagicMock()
    audit_repository = MagicMock()
    audit_repository.list_for_project_id.return_value = audit_entries
    link_repository = MagicMock()
    link_repository.list_for_project.return_value = links
    team_repository = MagicMock()
    team_repository.list_all.return_value = team

    monkeypatch.setattr(recovery, "SessionLocal", lambda: session)
    monkeypatch.setattr(
        recovery, "AuditLogRepository", lambda session: audit_repository
    )
    monkeypatch.setattr(
        recovery, "TaskJiraLinkRepository", lambda session: link_repository
    )
    monkeypatch.setattr(recovery, "TeamRepository", lambda session: team_repository)
    return session, audit_repository, link_repository, team_repository


def test_recovery_dry_run_ignores_unlinked_and_skips_assigned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect unlinked tasks and already-assigned Jira issues from reassignment."""
    tasks = [make_task("Build API"), make_task("Write tests"), make_task("Deploy app")]
    entries = [
        approved_entry(tasks[:1], decision="reject"),
        approved_entry(tasks, decision="modify"),
        {"decision_type": "plan_approval", "human_decision": "reject", "final_payload": None},
    ]
    links = [
        {"task_title": "Build API", "jira_issue_key": "AIPM-1"},
        {"task_title": "Write tests", "jira_issue_key": "AIPM-2"},
    ]
    member = TeamMember(
        name="Rahul",
        skills={"python": "high"},
        jira_account_id="account-rahul",
    )
    patch_dependencies(monkeypatch, entries, links, [member])
    monkeypatch.setattr(
        recovery,
        "get_issue",
        lambda issue_key: MagicMock(
            assignee_account_id="already-assigned" if issue_key == "AIPM-1" else None
        ),
    )
    agent = MagicMock(
        return_value=AssignmentOutput(
            assignments=[
                TaskAssignment(
                    task_title="Write tests",
                    recommended_assignee="Rahul",
                    reason="Relevant testing skills.",
                )
            ]
        )
    )
    monkeypatch.setattr(recovery, "run_assignment_agent", agent)
    create_issue = MagicMock()
    monkeypatch.setattr("app.integrations.jira.client.create_issue", create_issue)

    result = recovery.recover_assignments(12)

    assert result["skipped_already_assigned"] == ["AIPM-1"]
    assert result["would_assign"] == {"AIPM-2": "Rahul"}
    assert result["assigned"] == {}
    assert result["unassigned"] == {}
    assert result["errors"] == {}
    agent.assert_called_once_with([tasks[1]], [member])
    create_issue.assert_not_called()


def test_recovery_requires_matching_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    """Protect recovery from using rejected or unrelated audit decisions."""
    patch_dependencies(
        monkeypatch,
        [
            {
                "decision_type": "plan_approval",
                "human_decision": "reject",
                "final_payload": None,
            },
            {
                **approved_entry([make_task("Wrong project")]),
                "decision_type": "risk_approval",
            },
        ],
        [],
        [],
    )

    with pytest.raises(recovery.RecoveryError, match="No approved or modified plan"):
        recovery.recover_assignments(12)


def test_recovery_requires_team_members(monkeypatch: pytest.MonkeyPatch) -> None:
    """Protect recovery from silently proceeding when the persisted roster is empty."""
    tasks = [make_task("Build API")]
    patch_dependencies(
        monkeypatch,
        [approved_entry(tasks)],
        [{"task_title": "Build API", "jira_issue_key": "AIPM-1"}],
        [],
    )
    monkeypatch.setattr(
        recovery,
        "get_issue",
        lambda issue_key: MagicMock(assignee_account_id=None),
    )

    with pytest.raises(recovery.RecoveryError, match="No team members"):
        recovery.recover_assignments(12)


def test_recovery_continues_after_assignment_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect later Jira assignments from being skipped after one issue fails."""
    tasks = [make_task("Build API"), make_task("Write tests")]
    member = TeamMember(
        name="Rahul",
        skills={"python": "high"},
        jira_account_id="account-rahul",
    )
    patch_dependencies(
        monkeypatch,
        [approved_entry(tasks)],
        [
            {"task_title": "Build API", "jira_issue_key": "AIPM-1"},
            {"task_title": "Write tests", "jira_issue_key": "AIPM-2"},
        ],
        [member],
    )
    monkeypatch.setattr(
        recovery,
        "get_issue",
        lambda issue_key: MagicMock(assignee_account_id=None),
    )
    monkeypatch.setattr(
        recovery,
        "run_assignment_agent",
        lambda pending, roster: AssignmentOutput(
            assignments=[
                TaskAssignment(
                    task_title=task.title,
                    recommended_assignee="Rahul",
                    reason="Relevant skills.",
                )
                for task in pending
            ]
        ),
    )
    assign_issue = MagicMock(
        side_effect=[JiraClientError("rejected"), None]
    )
    monkeypatch.setattr(recovery, "assign_issue", assign_issue)

    result = recovery.recover_assignments(12, apply=True)

    assert result["errors"] == {"AIPM-1": "rejected"}
    assert result["assigned"] == {"AIPM-2": "Rahul"}
    assert assign_issue.call_count == 2


def test_recovery_leaves_unsuitable_task_unassigned_and_reports_missing_account_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect unassigned reasons and report roster members without Jira identities."""
    tasks = [make_task("Build API"), make_task("Write tests")]
    member = TeamMember(name="Rahul", skills={"python": "high"})
    patch_dependencies(
        monkeypatch,
        [approved_entry(tasks)],
        [
            {"task_title": "Build API", "jira_issue_key": "AIPM-1"},
            {"task_title": "Write tests", "jira_issue_key": "AIPM-2"},
        ],
        [member],
    )
    monkeypatch.setattr(
        recovery,
        "get_issue",
        lambda issue_key: MagicMock(assignee_account_id=None),
    )
    monkeypatch.setattr(
        recovery,
        "run_assignment_agent",
        lambda pending, roster: AssignmentOutput(
            assignments=[
                TaskAssignment(
                    task_title="Build API",
                    recommended_assignee=None,
                    reason="No relevant skill match.",
                ),
                TaskAssignment(
                    task_title="Write tests",
                    recommended_assignee="Rahul",
                    reason="Relevant skills.",
                ),
            ]
        ),
    )

    result = recovery.recover_assignments(12)

    assert result["unassigned"] == {"AIPM-1": "No relevant skill match."}
    assert result["errors"] == {
        "AIPM-2": "Team member 'Rahul' has no jira_account_id"
    }
    assert result["would_assign"] == {}
    assert result["assigned"] == {}
