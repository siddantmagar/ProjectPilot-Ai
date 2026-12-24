from app.models.health import HealthStatus


def compute_health(progress_output, risk_output, risk_register=None) -> HealthStatus:
    """Classify health using persisted risk scores when available, otherwise risk levels."""
    total_tasks = progress_output.total_tasks
    overdue_count = len(progress_output.overdue_task_titles)
    overdue_percent = overdue_count / total_tasks * 100 if total_tasks else 0

    if risk_register is not None:
        highest_score = max((entry["score"] for entry in risk_register), default=0)
        risk_count = max(len(risk_register), len(risk_output.risks))
        if highest_score >= 9 or overdue_percent > 20:
            reasons = []
            if highest_score >= 9:
                reasons.append(f"highest risk score {highest_score}")
            if overdue_percent > 20:
                reasons.append(f"{overdue_percent:.1f}% of tasks overdue")
            return HealthStatus(status="red", explanation="Red: " + " and ".join(reasons) + ".")

        if risk_count or progress_output.blocked_tasks > 0:
            reasons = []
            if risk_count:
                risk_label = "risk" if risk_count == 1 else "risks"
                reasons.append(
                    f"{risk_count} {risk_label} identified, highest score {highest_score}"
                )
            if progress_output.blocked_tasks > 0:
                reasons.append(f"{progress_output.blocked_tasks} blocked task(s)")
            return HealthStatus(status="yellow", explanation="Yellow: " + " and ".join(reasons) + ".")

        return HealthStatus(status="green", explanation="Green: no risks or blocked tasks identified.")

    has_high_risk = any(risk.risk_level == "high" for risk in risk_output.risks)

    if has_high_risk or overdue_percent > 20:
        reasons = []
        if has_high_risk:
            reasons.append("at least one high risk")
        if overdue_percent > 20:
            reasons.append(f"{overdue_percent:.1f}% of tasks overdue")
        return HealthStatus(status="red", explanation="Red: " + " and ".join(reasons) + ".")

    if risk_output.risks or progress_output.blocked_tasks > 0:
        reasons = []
        if risk_output.risks:
            risk_count = len(risk_output.risks)
            risk_label = "risk" if risk_count == 1 else "risks"
            reasons.append(f"{risk_count} {risk_label} identified")
        if progress_output.blocked_tasks > 0:
            reasons.append(f"{progress_output.blocked_tasks} blocked task(s)")
        return HealthStatus(status="yellow", explanation="Yellow: " + " and ".join(reasons) + ".")

    return HealthStatus(status="green", explanation="Green: no risks or blocked tasks identified.")
