"""An ingested activity's gear fits it when the gear's type changes while the source file is being stored.

Storing the file ends the ingestion's transaction, so the gear is resolved after it: a gear type change committed
while the file was stored is the type the activity is checked against.
"""

import pytest

import core.config as core_config
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.gears.gear.crud as gear_crud
import modules.gears.gear.schema as gear_schema
from tests._factories.gears import make_gear
from tests._factories.ingestion import activities_of, fit_file, set_default_gear
from tests._factories.users import make_user

_API = core_config.ROOT_PATH


@pytest.fixture
def runner(committed_sessions, sign_in, monkeypatch):
    """A signed-in user whose runs default to a pair of shoes that become a bike while an upload stores its file."""
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC")
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        set_default_gear(db, user.id, run=[shoes.id])
        db.commit()
    stage_file = pipeline_service.activity_file_storage_integration.stage_file

    def stage_while_the_shoes_become_a_bike(*args, **kwargs):
        with committed_sessions() as db:
            gear_crud.edit_gear(
                shoes.id, gear_schema.GearUpdate(gear_type=gear_schema.GearType.BIKE), user.id, db, if_match="*"
            )
            db.commit()
        return stage_file(*args, **kwargs)

    monkeypatch.setattr(
        pipeline_service.activity_file_storage_integration, "stage_file", stage_while_the_shoes_become_a_bike
    )
    return sign_in(user)


@pytest.mark.parametrize("content", [fit_file(), fit_file(activities=2, multisport=True)], ids=["single", "multisport"])
def test_gear_that_became_another_type_while_the_file_was_stored_is_left_out(runner, pool, committed_sessions, content):
    runner.client.post(f"{_API}/activities/upload", files={"file": ("run.fit", content)})
    pool.drain()

    activities = activities_of(committed_sessions, runner.user.id)
    assert activities
    assert [activity.gear_ids for activity in activities] == [[] for _ in activities]
