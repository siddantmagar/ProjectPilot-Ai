import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from app.database.connection import SessionLocal
from app.database.repositories import DuplicateJiraAccountError, TeamRepository
from app.integrations.jira.client import (
    JiraClientError,
    get_account_id_by_email,
    get_assignable_users_for_project,
)

load_dotenv()
st.set_page_config(page_title="Team - Project Pilot AI", layout="wide")
st.title("Team")
st.caption(
    "Jira provides identity. Skills and weekly capacity are stored here. "
    "Assignment uses skills; capacity is recorded but not used yet."
)

LEVELS = ["low", "medium", "high"]


def clean(value) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def flash(kind: str, text: str) -> None:
    st.session_state["team_msg"] = (kind, text)


if "team_msg" in st.session_state:
    kind, text = st.session_state.pop("team_msg")
    getattr(st, kind)(text)

session = SessionLocal()
try:
    repo = TeamRepository(session)
    members = repo.list_all()

    st.subheader("Current team")
    if members:
        st.dataframe(
            pd.DataFrame([
                {
                    "name": m.name,
                    "email": m.email or "-",
                    "capacity (h/week)": m.weekly_capacity_hours,
                    "skills": ", ".join(f"{k}:{v}" for k, v in m.skills.items()) or "none yet",
                    "jira account id": m.jira_account_id,
                }
                for m in members
            ]),
            hide_index=True,
        )
    else:
        st.info("No team members yet. Add one below.")

    if members:
        st.subheader("Edit skills and capacity")
        by_id = {m.jira_account_id: m for m in members}
        chosen = st.selectbox("Member", list(by_id), format_func=lambda i: by_id[i].name)
        member = by_id[chosen]
        version = st.session_state.get("team_v", 0)
        edited = st.data_editor(
            pd.DataFrame(
                [{"skill": k, "level": v} for k, v in member.skills.items()],
                columns=["skill", "level"],
            ),
            key=f"skills_{chosen}_{version}",
            num_rows="dynamic",
            hide_index=True,
            column_config={
                "skill": st.column_config.TextColumn("Skill", required=True),
                "level": st.column_config.SelectboxColumn("Level", options=LEVELS, required=True),
            },
        )
        capacity = st.number_input(
            "Weekly capacity (hours)", 1, 80, member.weekly_capacity_hours or 40, key=f"cap_{chosen}_{version}"
        )
        if st.button("Save changes"):
            skills, problems = {}, []
            for _, row in edited.iterrows():
                name, level = clean(row["skill"]).lower(), clean(row["level"])
                if not name and not level:
                    continue
                if name and level in LEVELS:
                    skills[name] = level
                else:
                    problems.append(name or "(blank skill)")
            if problems:
                st.error("Pick a level for: " + ", ".join(problems))
            else:
                repo.update_profile(chosen, skills, int(capacity))
                st.session_state["team_v"] = version + 1
                flash("success", f"Saved {member.name}.")
                st.rerun()

    st.subheader("Add a team member")
    tab_email, tab_import = st.tabs(["By email", "Import from the Jira project"])

    with tab_email:
        with st.form("add_by_email", clear_on_submit=True):
            email = st.text_input("Jira account email")
            cap = st.number_input("Weekly capacity (hours)", 1, 80, 40)
            submitted = st.form_submit_button("Look up in Jira and add")
        if submitted:
            if not email.strip():
                flash("error", "Enter an email address.")
            else:
                try:
                    user = get_account_id_by_email(email.strip())
                    repo.add(
                        name=user.display_name, jira_account_id=user.account_id,
                        weekly_capacity_hours=int(cap), skills={}, email=user.email or email.strip(),
                    )
                    flash("success", f"Added {user.display_name}. Set their skills under 'Edit skills and capacity'.")
                except DuplicateJiraAccountError:
                    flash("warning", "That person is already on the team.")
                except JiraClientError as error:
                    flash("error", f"Jira lookup failed: {error}. If they hide their email, use the import tab.")
            st.rerun()

    with tab_import:
        if st.button("Load people assignable in the Jira project"):
            try:
                st.session_state["jira_users"] = [
                    {"account_id": u.account_id, "name": u.display_name, "email": u.email}
                    for u in get_assignable_users_for_project()
                ]
            except JiraClientError as error:
                flash("error", f"Could not load Jira users: {error}")
                st.rerun()
        known = {m.jira_account_id for m in members}
        candidates = [u for u in st.session_state.get("jira_users", []) if u["account_id"] not in known]
        if "jira_users" in st.session_state and not candidates:
            st.info("Everyone assignable in the Jira project is already on the team.")
        if candidates:
            labels = {u["account_id"]: u["name"] for u in candidates}
            picked = st.multiselect("Select people to import", list(labels), format_func=labels.get)
            cap_import = st.number_input("Weekly capacity (hours)", 1, 80, 40, key="cap_import")
            if st.button("Import selected") and picked:
                added = 0
                for u in candidates:
                    if u["account_id"] in picked:
                        try:
                            repo.add(
                                name=u["name"], jira_account_id=u["account_id"],
                                weekly_capacity_hours=int(cap_import), skills={}, email=u["email"],
                            )
                            added += 1
                        except DuplicateJiraAccountError:
                            pass
                flash("success", f"Imported {added} member(s). Set their skills under 'Edit skills and capacity'.")
                st.rerun()
finally:
    session.close()