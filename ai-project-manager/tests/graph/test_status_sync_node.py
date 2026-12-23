from unittest.mock import MagicMock

from app.graph.nodes import status_sync_node
from app.integrations.jira import client


def jira_issue(
    key: str,
    status_name: str,
    category: str,
    flagged: bool = False,
    assignee: dict | None = None,
) -> dict:
    """Create a raw Jira issue payload for status-sync tests."""
    return {
        "key": key,
        "fields": {
            "summary": f"Summary for {key}",
            "status": {
                "name": status_name,
                "statusCategory": {"name": category},
            },
            "flagged": flagged,
            "assignee": assignee,
        },
    }


def sync_state() -> dict:
    """Create state with two tracked Jira keys and numeric IDs."""
    return {
        "jira_issue_keys": {
            "Build API": "AIPM-1",
            "Write tests": "AIPM-2",
        },
        "jira_issue_ids": {
            "Build API": "1001",
            "Write tests": "1002",
        },
    }


def test_syncs_statuses_for_tracked_issues(monkeypatch) -> None:
    """Protect against tracked Jira issues failing to become internal statuses."""
    state = sync_state()
    mock_search = MagicMock(
        return_value=[
            jira_issue("AIPM-1", "To Do", "In Progress"),
            jira_issue("AIPM-2", "Done", "Done"),
        ]
    )
    monkeypatch.setattr(client, "search_issues_by_keys", mock_search)
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    statuses = {status.task_title: status for status in result["statuses"]}
    assert len(statuses) == 2
    assert statuses["Build API"].status == "todo"
    assert statuses["Write tests"].status == "done"
    assert statuses["Build API"].jira_status_name == "To Do"


def test_ignores_issues_not_created_by_this_run(monkeypatch) -> None:
    """Protect against unrelated project issues entering this run's task state."""
    state = sync_state()
    mock_search = MagicMock(
        return_value=[
            jira_issue("AIPM-1", "To Do", "To Do"),
            jira_issue("AIPM-2", "In Progress", "In Progress"),
            jira_issue("AIPM-999", "Done", "Done"),
        ]
    )
    monkeypatch.setattr(client, "search_issues_by_keys", mock_search)
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    assert len(result["statuses"]) == 2
    assert {status.task_title for status in result["statuses"]} == {
        "Build API",
        "Write tests",
    }


def test_passes_reconcile_ids_from_state(monkeypatch) -> None:
    """Protect against status sync reconciling issue keys instead of numeric IDs."""
    state = sync_state()
    mock_search = MagicMock(return_value=[])
    monkeypatch.setattr(client, "search_issues_by_keys", mock_search)
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    status_sync_node(state)

    mock_search.assert_called_once_with(
        ["AIPM-1", "AIPM-2"],
        reconcile_issue_ids=["1001", "1002"],
    )


def test_sets_is_overdue_from_flagged_field(monkeypatch) -> None:
    """Protect against losing Jira flagged state when building task statuses."""
    state = sync_state()
    mock_search = MagicMock(
        return_value=[jira_issue("AIPM-1", "In Progress", "In Progress", flagged=True)]
    )
    monkeypatch.setattr(client, "search_issues_by_keys", mock_search)
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    assert result["statuses"][0].is_overdue is True


def test_captures_assignee_display_name_and_account_id(monkeypatch) -> None:
    """Protect against dropping Jira assignee identity during status sync."""
    state = sync_state()
    monkeypatch.setattr(
        client,
        "search_issues_by_keys",
        MagicMock(
            return_value=[
                jira_issue(
                    "AIPM-1",
                    "In Progress",
                    "In Progress",
                    assignee={"displayName": "Rahul", "accountId": "acct-1"},
                )
            ]
        ),
    )
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    assert result["assignees"]["Build API"] == ("Rahul", "acct-1")
    assert result["assignees"]["Write tests"] == (None, None)


def test_null_assignee_returns_none_pair(monkeypatch) -> None:
    """Protect against null Jira assignees becoming stale persisted assignments."""
    state = sync_state()
    monkeypatch.setattr(
        client,
        "search_issues_by_keys",
        MagicMock(
            return_value=[jira_issue("AIPM-1", "To Do", "To Do", assignee=None)]
        ),
    )
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    assert result["assignees"]["Build API"] == (None, None)


def test_missing_search_result_falls_back_to_get_issue(monkeypatch) -> None:
    """Protect against eventual-consistency misses leaving a tracked task unreported."""
    state = sync_state()
    mock_search = MagicMock(return_value=[jira_issue("AIPM-1", "To Do", "To Do")])
    mock_get_issue = MagicMock(
        return_value=client.JiraIssueResponse(
            key="AIPM-2",
            summary="Write tests",
            status="Testing",
            assignee_account_id="acct-write-tests",
        )
    )
    monkeypatch.setattr(client, "search_issues_by_keys", mock_search)
    monkeypatch.setattr(client, "get_issue", mock_get_issue)
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    assert mock_get_issue.call_args.args == ("AIPM-2",)
    fallback_status = next(
        status for status in result["statuses"] if status.task_title == "Write tests"
    )
    assert fallback_status.status == "in_progress"
    assert fallback_status.jira_status_name == "Testing"
    assert fallback_status.is_overdue is False
    assert result["assignees"]["Write tests"] == (None, "acct-write-tests")


def test_fallback_404_produces_unknown_status(monkeypatch) -> None:
    """Protect against deleted/missing Jira issues aborting status synchronization."""
    state = sync_state()
    monkeypatch.setattr(client, "search_issues_by_keys", MagicMock(return_value=[]))
    monkeypatch.setattr(
        client,
        "get_issue",
        MagicMock(side_effect=client.JiraClientError("not found", status_code=404)),
    )
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    assert len(result["statuses"]) == 2
    assert all(status.status == "unknown" for status in result["statuses"])
    assert all(status.jira_status_name is None for status in result["statuses"])
    assert all(status.is_overdue is False for status in result["statuses"])
    assert all(value == (None, None) for value in result["assignees"].values())


def test_returns_one_status_per_tracked_task_title(monkeypatch) -> None:
    """Protect against search omissions or unrelated results changing tracked status count."""
    state = sync_state()
    monkeypatch.setattr(
        client,
        "search_issues_by_keys",
        MagicMock(return_value=[jira_issue("AIPM-1", "To Do", "To Do")]),
    )
    monkeypatch.setattr(
        client,
        "get_issue",
        MagicMock(
            return_value=client.JiraIssueResponse(
                key="AIPM-2", summary="Write tests", status="Done"
            )
        ),
    )
    monkeypatch.setenv("JIRA_PROJECT_KEY", "AIPM")

    result = status_sync_node(state)

    assert len(result["statuses"]) == len(state["jira_issue_keys"])
    assert {status.task_title for status in result["statuses"]} == set(
        state["jira_issue_keys"]
    )
    assert set(result["assignees"]) == set(state["jira_issue_keys"])
