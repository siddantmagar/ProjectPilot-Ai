import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from app.database.connection import SessionLocal
from app.database.repositories import AuditLogRepository, ProjectRepository

load_dotenv()
st.set_page_config(page_title="Approvals - Project Pilot AI", layout="wide")
st.title("Approvals")
st.caption("Every plan the AI proposed for review, and the decision taken.")

LABEL = {"approve": "Approved", "modify": "Modified", "reject": "Rejected"}

session = SessionLocal()
try:
    audit = AuditLogRepository(session)
    entries = []
    for project in ProjectRepository(session).list_all():
        for entry in audit.list_for_project_id(project["id"]):
            entries.append({**entry, "project_id": project["id"], "goal": project["goal"]})

    if not entries:
        st.info("No decisions recorded yet.")
        st.stop()

    entries.sort(key=lambda e: e.get("created_at", ""), reverse=True)

    def when(e):
        return e.get("created_at", "")[:19].replace("T", " ")

    def tasks_of(payload):
        return (payload or {}).get("tasks", [])

    st.dataframe(
        pd.DataFrame([
            {
                "when (UTC)": when(e),
                "project": f"#{e['project_id']}",
                "goal": e["goal"],
                "decision": LABEL.get(e.get("human_decision"), e.get("human_decision")),
                "tasks proposed": len(tasks_of(e.get("proposed_payload"))),
            }
            for e in entries
        ]),
        hide_index=True,
        use_container_width="stretch",
    )

    st.subheader("Plan detail")
    pick = st.selectbox(
        "Decision",
        range(len(entries)),
        format_func=lambda i: f"{when(entries[i])}  |  #{entries[i]['project_id']}  |  "
        f"{LABEL.get(entries[i].get('human_decision'), entries[i].get('human_decision'))}",
    )
    chosen = entries[pick]
    st.write(f"Project #{chosen['project_id']}: {chosen['goal']}")

    st.markdown("Proposed by the AI")
    proposed = tasks_of(chosen.get("proposed_payload"))
    if proposed:
        st.dataframe(pd.DataFrame(proposed), hide_index=True, use_container_width="stretch")

    final = tasks_of(chosen.get("final_payload"))
    if chosen.get("human_decision") == "modify" and final:
        st.markdown("Final plan after your edits")
        st.dataframe(pd.DataFrame(final), hide_index=True, use_container_width="stretch")
    elif chosen.get("human_decision") == "reject":
        st.warning("This plan was rejected. No Jira issues were created.")
finally:
    session.close()