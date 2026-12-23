"""Sleep stages carry timestamps, and the JSON column that stores them must accept those."""

from datetime import UTC, date, datetime

import pytest

import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.crud as health_sleep_crud
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_sleep.service as health_sleep_service
from tests._factories.health import manual_source
from tests._factories.users import make_user

_START = datetime(2026, 1, 1, 22, 0, tzinfo=UTC)
_MIDDLE = datetime(2026, 1, 1, 23, 0, tzinfo=UTC)
_END = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)


@pytest.fixture
def user(db):
    return make_user(db, timezone="UTC")


def _stages(*bounds: tuple[datetime, datetime]) -> list[health_sleep_schema.HealthSleepStage]:
    return [
        health_sleep_schema.HealthSleepStage(
            stage_type=health_sleep_schema.SleepStageType.DEEP,
            start_time_gmt=start,
            end_time_gmt=end,
            duration_seconds=int((end - start).total_seconds()),
        )
        for start, end in bounds
    ]


def _assert_stage_times(record: health_sleep_schema.HealthSleepRead, *bounds: tuple[datetime, datetime]) -> None:
    assert record.sleep_stages is not None
    assert [(stage.start_time_gmt, stage.end_time_gmt) for stage in record.sleep_stages] == list(bounds)


class TestStageTimestamps:
    def test_create_stores_stage_timestamps(self, db, user):
        created = health_sleep_crud.create_health_sleep(
            user.id,
            manual_source(db, user.id),
            health_sleep_schema.HealthSleepCreate(date=date(2026, 1, 1), sleep_stages=_stages((_START, _MIDDLE))),
            db,
        )

        read = health_sleep_crud.get_health_sleep_by_id(user.id, created.id, db)
        _assert_stage_times(read, (_START, _MIDDLE))

    def test_edit_stores_stage_timestamps(self, db, user):
        created = health_sleep_crud.create_health_sleep(
            user.id, manual_source(db, user.id), health_sleep_schema.HealthSleepCreate(date=date(2026, 1, 1)), db
        )

        health_sleep_crud.edit_health_sleep(
            user.id,
            created.id,
            health_sleep_schema.HealthSleepUpdate(sleep_stages=_stages((_MIDDLE, _END))),
            db,
            if_match='"1"',
        )

        _assert_stage_times(health_sleep_crud.get_health_sleep_by_id(user.id, created.id, db), (_MIDDLE, _END))

    def test_upsert_creates_then_updates_with_stage_timestamps(self, db, user):
        day = date(2026, 1, 1)
        health_sleep_service.stage_upsert_health_sleep(
            user.id, health_sleep_contracts.HealthSleepImport(date=day, sleep_stages=_stages((_START, _MIDDLE))), db
        )

        updated = health_sleep_service.stage_upsert_health_sleep(
            user.id, health_sleep_contracts.HealthSleepImport(date=day, sleep_stages=_stages((_MIDDLE, _END))), db
        )

        _assert_stage_times(health_sleep_crud.get_health_sleep_by_id(user.id, updated.id, db), (_MIDDLE, _END))


class TestSleepStagesDump:
    @pytest.mark.parametrize("mode", ["python", "json"])
    def test_dump_is_json_safe_in_every_mode(self, mode):
        dumped = health_sleep_contracts.HealthSleepImport(sleep_stages=_stages((_START, _MIDDLE))).model_dump(mode=mode)

        assert dumped["sleep_stages"][0]["start_time_gmt"] == _START.isoformat().replace("+00:00", "Z")

    def test_the_response_schema_keeps_the_stage_model(self):
        schema = health_sleep_schema.HealthSleepRead.model_json_schema(mode="serialization")

        array = next(option for option in schema["properties"]["sleep_stages"]["anyOf"] if option["type"] == "array")
        assert array["items"] == {"$ref": "#/$defs/HealthSleepStage"}

    def test_no_stages_dump_as_none(self):
        assert health_sleep_contracts.HealthSleepImport().model_dump()["sleep_stages"] is None
