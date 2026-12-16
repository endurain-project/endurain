"""Training thresholds against the real database: the value in force on a date, and the one-value-per-slot rule."""

from datetime import date

import pytest

import core.exceptions as core_exceptions
import modules.training.training_thresholds.crud as crud
import modules.training.training_thresholds.schema as schema
from tests._factories.training import make_threshold


class TestResolveEntered:
    def test_no_rows_resolve_to_nothing(self, db, user):
        assert crud.resolve_entered(user.id, "max_hr", None, date(2024, 6, 1), db) is None

    def test_one_global_row_is_the_value_after_its_date(self, db, user):
        row = make_threshold(db, user.id, value=180, effective_from=date(2024, 1, 1))

        assert crud.resolve_entered(user.id, "max_hr", None, date(2024, 6, 1), db) == row

    def test_the_latest_row_on_or_before_the_date_is_in_force(self, db, user):
        make_threshold(db, user.id, value=180, effective_from=date(2024, 1, 1))
        make_threshold(db, user.id, value=185, effective_from=date(2025, 1, 1))

        def value_on(day):
            found = crud.resolve_entered(user.id, "max_hr", None, day, db)
            return found.value if found else None

        assert (value_on(date(2024, 6, 1)), value_on(date(2025, 6, 1)), value_on(date(2025, 1, 1))) == (180, 185, 185)

    def test_a_date_before_every_row_takes_the_earliest_row(self, db, user):
        make_threshold(db, user.id, value=180, effective_from=date(2024, 1, 1))
        make_threshold(db, user.id, value=185, effective_from=date(2025, 1, 1))

        found = crud.resolve_entered(user.id, "max_hr", None, date(2023, 6, 1), db)

        assert found is not None and found.value == 180

    def test_a_row_for_the_sport_wins_over_a_newer_row_for_all_sports(self, db, user):
        bike = make_threshold(db, user.id, sport="bike", value=175, effective_from=date(2023, 1, 1))
        make_threshold(db, user.id, value=190, effective_from=date(2025, 1, 1))

        assert crud.resolve_entered(user.id, "max_hr", "bike", date(2025, 6, 1), db) == bike

    def test_a_later_row_for_the_sport_leaves_the_all_sports_value_in_force_before_it(self, db, user):
        every = make_threshold(db, user.id, value=190, effective_from=date(2022, 1, 1))
        run = make_threshold(db, user.id, sport="run", value=185, effective_from=date(2026, 12, 1))

        assert crud.resolve_entered(user.id, "max_hr", "run", date(2025, 6, 1), db) == every
        assert crud.resolve_entered(user.id, "max_hr", "run", date(2026, 12, 10), db) == run

    def test_with_nothing_in_force_the_earliest_row_for_the_sport_wins_over_the_earliest_for_all_sports(self, db, user):
        make_threshold(db, user.id, value=190, effective_from=date(2026, 6, 1))
        run = make_threshold(db, user.id, sport="run", value=185, effective_from=date(2026, 12, 1))

        assert crud.resolve_entered(user.id, "max_hr", "run", date(2025, 6, 1), db) == run

    def test_a_row_for_the_sport_in_force_wins_over_a_newer_all_sports_row_in_force(self, db, user):
        make_threshold(db, user.id, value=190, effective_from=date(2025, 1, 1))
        run = make_threshold(db, user.id, sport="run", value=185, effective_from=date(2023, 1, 1))

        assert crud.resolve_entered(user.id, "max_hr", "run", date(2025, 6, 1), db) == run

    def test_another_sport_falls_back_to_the_row_for_all_sports(self, db, user):
        make_threshold(db, user.id, sport="bike", value=175)
        every = make_threshold(db, user.id, value=190)

        assert crud.resolve_entered(user.id, "max_hr", "run", date(2024, 6, 1), db) == every

    def test_rows_for_a_sport_alone_do_not_answer_for_all_sports(self, db, user):
        make_threshold(db, user.id, sport="bike", value=175)

        assert crud.resolve_entered(user.id, "max_hr", None, date(2024, 6, 1), db) is None

    def test_another_users_rows_are_never_returned(self, db, user, other):
        make_threshold(db, other.id, value=170)

        assert crud.resolve_entered(user.id, "max_hr", None, date(2024, 6, 1), db) is None

    def test_another_metrics_rows_are_never_returned(self, db, user):
        make_threshold(db, user.id, metric="resting_hr", value=50)

        assert crud.resolve_entered(user.id, "max_hr", None, date(2024, 6, 1), db) is None


class TestCreate:
    @pytest.mark.parametrize("sport", [None, "bike"])
    def test_a_second_value_for_the_same_slot_is_a_conflict(self, db, user, sport):
        make_threshold(db, user.id, sport=sport)

        with pytest.raises(core_exceptions.ConflictError):
            make_threshold(db, user.id, sport=sport, value=185)

    def test_the_same_date_for_another_sport_is_accepted(self, db, user):
        make_threshold(db, user.id)

        assert make_threshold(db, user.id, sport="bike").sport == "bike"


class TestListing:
    def test_the_page_and_the_count_follow_the_metric_filter(self, db, user, other):
        make_threshold(db, user.id)
        make_threshold(db, user.id, metric="ftp", sport="bike", value=250)
        make_threshold(db, other.id)

        everything = crud.get_thresholds_page(user.id, db, limit=10, offset=0)
        only_ftp = crud.get_thresholds_page(user.id, db, "ftp", limit=10, offset=0)

        assert (len(everything), crud.count_thresholds(user.id, db)) == (2, 2)
        assert ([t.metric for t in only_ftp], crud.count_thresholds(user.id, db, "ftp")) == (["ftp"], 1)
        assert len(crud.list_thresholds(user.id, db)) == 2


class TestWrites:
    def test_a_partial_update_changes_only_the_sent_fields(self, db, user):
        row = make_threshold(db, user.id, value=190)

        updated = crud.update_threshold(user.id, row.id, schema.TrainingThresholdUpdate(value=195), db, if_match='"1"')

        assert (updated.value, updated.effective_from, updated.version) == (195, row.effective_from, 2)

    def test_a_stale_if_match_is_refused(self, db, user):
        row = make_threshold(db, user.id)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.delete_threshold(user.id, row.id, db, if_match='"9"')

    def test_a_delete_removes_the_row(self, db, user):
        row = make_threshold(db, user.id)

        crud.delete_threshold(user.id, row.id, db, if_match='"1"')

        assert not crud.threshold_exists(user.id, row.id, db)

    def test_another_users_row_is_not_found(self, db, user, other):
        row = make_threshold(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            crud.get_threshold(user.id, row.id, db)
