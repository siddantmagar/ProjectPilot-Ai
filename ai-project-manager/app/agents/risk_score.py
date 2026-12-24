def score_risk(task, status_entry) -> dict:
    """Score risk deterministically from task priority and current status."""
    is_high_priority_todo = (
        task.priority == "high" and status_entry.status == "todo"
    )
    if status_entry.is_overdue or status_entry.status == "blocked":
        probability = 3
    elif is_high_priority_todo:
        probability = 2
    else:
        probability = 1

    impact = {"low": 1, "medium": 2, "high": 3}[task.priority]
    return {
        "probability": probability,
        "impact": impact,
        "score": probability * impact,
    }


def severity_band(score: int) -> str:
    """Return a display severity band for a numeric risk score."""
    if score >= 9:
        return "high"
    if score >= 5:
        return "medium"
    return "low"
