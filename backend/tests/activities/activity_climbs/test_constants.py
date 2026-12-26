"""The grade tables: a grade's code is its place in the FIT profile's list, so each list must be whole."""

import pytest

import modules.activities.activity_climbs.constants as climbs_constants
from modules.activities.activity_climbs.constants import ClimbGradeScale


@pytest.mark.parametrize(
    ("scale", "last_code", "easiest", "hardest"),
    [
        (ClimbGradeScale.UIAA, 27, "I", "XII-"),
        (ClimbGradeScale.FRENCH, 29, "1", "9b"),
        (ClimbGradeScale.BRITISH_ADJECTIVAL, 20, "M", "E11"),
        (ClimbGradeScale.BRITISH_TECHNICAL, 14, "1", "7c"),
        (ClimbGradeScale.EWBANK, 34, "4", "38"),
        (ClimbGradeScale.BRAZILIAN, 26, "2", "12b"),
        (ClimbGradeScale.SAXON, 23, "I", "XIIc"),
        (ClimbGradeScale.VERMIN, 18, "VB", "V17"),
        (ClimbGradeScale.FONT, 25, "1", "9A"),
        (ClimbGradeScale.DANKYU, 11, "7 kyu", "5 dan"),
        (ClimbGradeScale.YDS, 68, "5.1", "5.15+"),
    ],
)
def test_each_scale_names_its_first_and_last_code_and_none_after(scale, last_code, easiest, hardest):
    names = [climbs_constants.grade_name(scale, code) for code in range(last_code + 1)]

    assert (names[0], names[-1]) == (easiest, hardest)
    assert None not in names
    assert len(set(names)) == len(names)
    assert climbs_constants.grade_name(scale, last_code + 1) is None
    assert climbs_constants.grade_rank(scale, last_code + 1) is None


@pytest.mark.parametrize(
    ("scale", "code", "name"),
    [
        (ClimbGradeScale.VERMIN, 6, "V5"),
        (ClimbGradeScale.FONT, 8, "6A+"),
        (ClimbGradeScale.FRENCH, 10, "6a+"),
        (ClimbGradeScale.UIAA, 14, "VII+"),
        (ClimbGradeScale.YDS, 9, "5.10"),
        (ClimbGradeScale.YDS, 10, "5.10a"),
        (ClimbGradeScale.YDS, 38, "5.15d"),
        (ClimbGradeScale.YDS, 39, "5.1-"),
        (ClimbGradeScale.YDS, 57, "5.10-"),
        (ClimbGradeScale.YDS_PM, 3, None),
        (None, 3, None),
        (ClimbGradeScale.VERMIN, None, None),
    ],
)
def test_a_code_is_the_grade_the_profile_gives_it(scale, code, name):
    assert climbs_constants.grade_name(scale, code) == name


def test_yds_grades_rank_by_difficulty_and_not_by_code():
    codes = {climbs_constants.grade_name(ClimbGradeScale.YDS, code): code for code in range(69)}
    harder = ["5.9", "5.9+", "5.10-", "5.10a", "5.10b", "5.10", "5.10c", "5.10d", "5.10+", "5.11-"]

    ranks = [climbs_constants.grade_rank(ClimbGradeScale.YDS, codes[name]) for name in harder]

    assert ranks == sorted(ranks)
    assert len(set(ranks)) == len(harder)


def test_every_other_scale_ranks_a_grade_by_its_code():
    assert climbs_constants.grade_rank(ClimbGradeScale.VERMIN, 0) == 0
    assert climbs_constants.grade_rank(ClimbGradeScale.FONT, 8) == 8
