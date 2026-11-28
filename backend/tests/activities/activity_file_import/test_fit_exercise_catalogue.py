"""Tests that the FIT exercise catalogue reads canonical keys from the profile ``fitdecode`` ships."""

import fitdecode

import modules.activities.activity_file_import.fit_decoder as fit_decoder

_UNKNOWN_CODE = 60000


def test_known_codes_resolve_to_canonical_keys() -> None:
    catalogue = fit_decoder.get_exercise_catalogue()

    assert catalogue.category_key(0) == "bench_press"
    assert catalogue.exercise_key(0, 1) == "barbell_bench_press"
    assert catalogue.category_key(1) == "calf_raise"
    assert catalogue.exercise_key(1, 0) == "3_way_calf_raise"


def test_unknown_codes_return_none() -> None:
    catalogue = fit_decoder.get_exercise_catalogue()

    assert catalogue.category_key(_UNKNOWN_CODE) is None
    assert catalogue.exercise_key(0, _UNKNOWN_CODE) is None
    assert catalogue.exercise_key(_UNKNOWN_CODE, 0) is None


def test_every_category_with_a_name_enum_resolves_all_its_names() -> None:
    catalogue = fit_decoder.get_exercise_catalogue()
    types = fitdecode.profile.FIELD_TYPES
    categories = types["exercise_category"].enum
    name_enums = {
        key: types[f"{key}_exercise_name"].enum for key in categories.values() if f"{key}_exercise_name" in types
    }

    assert len(categories) == len(catalogue.categories)
    assert len(name_enums) == 51
    assert len(categories) + sum(len(enum) for enum in name_enums.values()) == 1899
    for code, key in categories.items():
        for name_code, name_key in name_enums.get(key, {}).items():
            assert catalogue.exercise_key(code, name_code) == name_key


def test_catalogue_is_cached() -> None:
    assert fit_decoder.get_exercise_catalogue() is fit_decoder.get_exercise_catalogue()
