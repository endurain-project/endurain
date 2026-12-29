"""Request-body schemas of the Garmin module reject keys they do not declare."""

import pytest
from pydantic import ValidationError

import modules.integrations.garmin.schema as garmin_schema

_STEP_UP = {"current_password": "pw"}
_CASES = [
    (garmin_schema.GarminLogin, {"username": "me", "password": "pw", "step_up": _STEP_UP}),
    (garmin_schema.MFARequest, {"mfa_code": "123456"}),
    (garmin_schema.GarminApiKeyLink, {"api_key": "key", "step_up": _STEP_UP}),
]


@pytest.mark.parametrize(("schema", "body"), _CASES, ids=[case[0].__name__ for case in _CASES])
def test_unknown_key_is_rejected(schema, body):
    schema(**body)

    with pytest.raises(ValidationError) as exc:
        schema(**body, unexpected="value")

    assert exc.value.errors()[0]["type"] == "extra_forbidden"


class TestMFARequestNormalisation:
    """A pasted or autofilled code reaches Garmin without separators."""

    @pytest.mark.parametrize("submitted", ["123456", " 123 456 ", "123-456", "123\t456\n"])
    def test_whitespace_and_dashes_are_stripped(self, submitted):
        assert garmin_schema.MFARequest(mfa_code=submitted).mfa_code == "123456"

    @pytest.mark.parametrize("submitted", ["", "  ", "---", "12$456"])
    def test_a_code_that_is_not_alphanumeric_is_rejected(self, submitted):
        with pytest.raises(ValidationError):
            garmin_schema.MFARequest(mfa_code=submitted)


def test_the_password_does_not_appear_in_the_login_repr():
    login = garmin_schema.GarminLogin(username="me@example.com", password="s3cret", step_up=_STEP_UP)

    assert "s3cret" not in repr(login)
    assert login.password.get_secret_value() == "s3cret"


class TestApiKeyLink:
    """A pasted key reaches Garmin without the whitespace around it, and never shows in a representation."""

    @pytest.mark.parametrize("submitted", ["key-1", "  key-1", "key-1\n", "\tkey-1 \r\n"])
    def test_surrounding_whitespace_is_stripped(self, submitted):
        assert garmin_schema.GarminApiKeyLink(api_key=submitted, step_up=_STEP_UP).api_key.get_secret_value() == "key-1"

    @pytest.mark.parametrize("submitted", ["", "   ", "\n\t", "k" * 501])
    def test_a_key_blank_after_stripping_or_too_long_is_rejected(self, submitted):
        with pytest.raises(ValidationError):
            garmin_schema.GarminApiKeyLink(api_key=submitted, step_up=_STEP_UP)

    def test_a_key_of_the_longest_length_is_accepted_after_stripping(self):
        assert (
            len(garmin_schema.GarminApiKeyLink(api_key=f" {'k' * 500} ", step_up=_STEP_UP).api_key.get_secret_value())
            == 500
        )

    def test_the_region_defaults_to_global(self):
        assert garmin_schema.GarminApiKeyLink(api_key="key", step_up=_STEP_UP).is_cn is False

    def test_the_key_does_not_appear_in_the_repr_or_a_dump(self):
        link = garmin_schema.GarminApiKeyLink(api_key="s3cret-key", step_up=_STEP_UP)

        assert "s3cret-key" not in repr(link)
        assert "s3cret-key" not in link.model_dump_json()

    @pytest.mark.parametrize("submitted", [" s3cret-key-" + "k" * 500, {"api_key": "s3cret-key"}])
    def test_a_refused_key_is_not_repeated_in_the_validation_error(self, submitted):
        with pytest.raises(ValidationError) as exc:
            garmin_schema.GarminApiKeyLink(api_key=submitted, step_up=_STEP_UP)

        assert "s3cret-key" not in str(exc.value)

    @pytest.mark.parametrize(
        "submitted",
        [
            "secret1\nsecret2",
            "secret1\rsecret2",
            "secret1\tsecret2",
            "secret1 secret2",
            "secret1\x00secret2",
            "sécret1",
        ],
        ids=["newline", "carriage-return", "tab", "space", "nul", "non-ascii"],
    )
    def test_a_key_that_is_not_visible_ascii_is_rejected_without_echoing_it(self, submitted):
        with pytest.raises(ValidationError) as exc:
            garmin_schema.GarminApiKeyLink(api_key=submitted, step_up=_STEP_UP)

        assert "secret1" not in str(exc.value) and "secret2" not in str(exc.value)
        assert "sécret1" not in str(exc.value)

    def test_a_key_of_every_visible_ascii_character_is_accepted(self):
        key = "".join(chr(code) for code in range(0x21, 0x7F))

        assert garmin_schema.GarminApiKeyLink(api_key=key, step_up=_STEP_UP).api_key.get_secret_value() == key


class TestStepUpIsRequired:
    @pytest.mark.parametrize(
        ("schema", "body"),
        [
            (garmin_schema.GarminLogin, {"username": "me", "password": "pw"}),
            (garmin_schema.GarminApiKeyLink, {"api_key": "key"}),
        ],
        ids=["password", "api-key"],
    )
    def test_a_link_without_a_step_up_is_rejected(self, schema, body):
        with pytest.raises(ValidationError) as exc:
            schema(**body)

        assert exc.value.errors()[0]["loc"] == ("step_up",)
