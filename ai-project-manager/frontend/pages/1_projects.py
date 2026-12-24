"""Projects page module."""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from app.reports.export import build_docx, build_pdf
from app.reports.service import generate_project_report

from app.database.connection import SessionLocal
from app.database.repositories import (
    ProjectRepository,
    ProjectSnapshotRepository,
    ProjectTaskRepository,
    RiskRegisterRepository,
)
from app.graph.refresh import refresh_project

load_dotenv()
st.set_page_config(page_title="Projects - Project Pilot AI", layout="wide")
st.title("Projects")

if "report_bundle" not in st.session_state:
    st.session_state["report_bundle"] = None
if "report_error" not in st.session_state:
    st.session_state["report_error"] = None

BADGE = {"green": "🟢", "yellow": "🟡", "red": "🔴"}
JIRA = os.getenv("JIRA_BASE_URL", "").rstrip("/")


def band(score: int) -> str:
    return "high" if score >= 9 else "medium" if score >= 5 else "low"


session = SessionLocal()
try:
    snaps = ProjectSnapshotRepository(session)
    tasks_repo = ProjectTaskRepository(session)
    register_repo = RiskRegisterRepository(session)
    projects = [p for p in ProjectRepository(session).list_all() if tasks_repo.list_for_project(p["id"])]

    if not projects:
        st.info("No projects yet. Create one on the main page.")
        st.stop()

    rows = []
    for p in projects:
        s = snaps.latest_for_project(p["id"])
        rows.append({
            "id": p["id"],
            "goal": p["goal"],
            "created": p["created_at"][:16],
            "health": BADGE.get(s["health_status"], "") + " " + s["health_status"] if s else "no snapshot",
            "complete %": s["completion_percent"] if s else None,
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width="stretch")

    st.divider()
    labels = {p["id"]: f"#{p['id']} - {p['goal'][:60]}" for p in projects}
    pid = st.selectbox("Project", list(labels), format_func=labels.get)

    if st.session_state.get("refresh_msg"):
        st.info(st.session_state.pop("refresh_msg"))

    if st.button("Refresh from Jira"):
        with st.spinner("Reading Jira and re-running risk and health (about 10-30 s)..."):
            try:
                refresh_project(pid)
                st.session_state["refresh_msg"] = "Refreshed."
            except Exception as error:
                st.session_state["refresh_msg"] = f"Refresh failed: {error}"
        st.rerun()

    latest = snaps.latest_for_project(pid)
    if latest is None:
        st.warning("No snapshot yet. Press Refresh.")
    else:
        st.subheader(f"{BADGE.get(latest['health_status'], '')} {latest['health_explanation']}")
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Complete", f"{latest['completion_percent']}%")
        c2.metric("Done", f"{latest['completed_tasks']}/{latest['total_tasks']}")
        c3.metric("In progress", latest["in_progress_tasks"])
        c4.metric("Blocked", latest["blocked_tasks"])
        c5.metric("Overdue", latest["overdue_count"])
        st.caption(f"Last refreshed {latest['created_at'][:19]} UTC")

        history = pd.DataFrame(snaps.list_for_project(pid)).sort_values("created_at")
        if len(history) > 1:
            st.line_chart(history.set_index("created_at")[["completion_percent"]])

    st.subheader("Tasks")
    task_rows = tasks_repo.list_for_project(pid)
    if task_rows:
        df = pd.DataFrame(task_rows)
        df["jira"] = df["jira_issue_key"].apply(lambda k: f"{JIRA}/browse/{k}" if k else None)
        cols = [
            c for c in [
                "title", "last_jira_status", "last_assignee",
                "priority", "estimated_days", "epic", "jira",
            ]
            if c in df.columns
        ]
        st.dataframe(
            df[cols],
            hide_index=True,
            use_container_width="stretch",
            column_config={
                "title": st.column_config.TextColumn("Task"),
                "last_jira_status": st.column_config.TextColumn("Status"),
                "last_assignee": st.column_config.TextColumn("Assignee"),
                "priority": st.column_config.TextColumn("Priority"),
                "estimated_days": st.column_config.NumberColumn("Estimated days"),
                "epic": st.column_config.TextColumn("Epic"),
                "jira": st.column_config.LinkColumn(
                    "Jira", display_text=r".*/browse/(.*)"
                ),
            },
        )
    else:
        st.info("No saved tasks for this project.")

    st.subheader("Risk register")
    reg = register_repo.list_for_project(pid)
    if reg:
        rdf = pd.DataFrame(reg)
        rdf["severity"] = rdf["score"].apply(band)
        cols = [c for c in ["task_title", "probability", "impact", "score", "severity", "reason", "recommendation"] if c in rdf.columns]
        st.dataframe(rdf[cols], hide_index=True, use_container_width="stretch")
    else:
        st.success("No risks in the register.")

    st.subheader("Report")
    if st.button("Generate report"):
        with st.spinner("Refreshing from Jira and writing the report..."):
            try:
                report_data = generate_project_report(pid)
                pdf_bytes = build_pdf(report_data)
                docx_bytes = build_docx(report_data)
                st.session_state["report_bundle"] = {
                    "project_id": pid,
                    "data": report_data,
                    "pdf_bytes": pdf_bytes,
                    "docx_bytes": docx_bytes,
                }
                st.session_state["report_error"] = None
            except Exception as error:
                st.session_state["report_error"] = f"Report failed: {error}"

    if st.session_state.get("report_error"):
        st.error(st.session_state["report_error"])
        st.session_state["report_error"] = None

    saved_report = st.session_state.get("report_bundle")
    if saved_report and saved_report["project_id"] == pid:
        data = saved_report["data"]
        st.caption(f"Generated {data['generated_at'][:19]} UTC")
        st.write(data["summary"])
        for item in data["recommendations"]:
            st.markdown(f"- {item}")

        left, right = st.columns(2)
        left.download_button(
            "Download PDF",
            saved_report["pdf_bytes"],
            file_name=f"project_{pid}_report.pdf",
            mime="application/pdf",
        )
        right.download_button(
            "Download DOCX",
            saved_report["docx_bytes"],
            file_name=f"project_{pid}_report.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
finally:
    session.close()