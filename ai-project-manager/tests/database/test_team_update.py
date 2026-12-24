import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.database.models  # noqa: F401
from app.database.connection import Base
from app.database.repositories import TeamMemberNotFoundError, TeamRepository


@pytest.fixture
def repo():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield TeamRepository(session)
    session.close()
    engine.dispose()


def test_update_profile_replaces_skills_and_capacity(repo):
    repo.add(name="A", jira_account_id="acc-1", weekly_capacity_hours=40, skills={"python": "high"})
    updated = repo.update_profile("acc-1", {"sql": "medium"}, 20)
    assert updated.skills == {"sql": "medium"}
    assert updated.weekly_capacity_hours == 20
    assert repo.get_by_jira_account_id("acc-1").skills == {"sql": "medium"}


def test_update_profile_unknown_member_raises(repo):
    with pytest.raises(TeamMemberNotFoundError):
        repo.update_profile("missing", {}, 40)