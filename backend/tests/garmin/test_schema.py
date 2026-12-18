"""Request-body schemas of the Garmin module reject keys they do not declare."""

import pytest
from pydantic import ValidationError

import modules.garmin.schema as garmin_schema

_CASES = [
    (garmin_schema.GarminLogin, {"username": "me", "password": "pw"}),
    (garmin_schema.MFARequest, {"mfa_code": "123456"}),
    (garmin_schema.GarminApiKeyLink, {"api_key": "key"}),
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
    login = garmin_schema.GarminLogin(username="me@example.com", password="s3cret")

    assert "s3cret" not in repr(login)
    assert login.password.get_secret_value() == "s3cret"


class TestApiKeyLink:
    """A pasted key reaches Garmin without the whitespace around it, and never shows in a representation."""

    @pytest.mark.parametrize("submitted", ["key-1", "  key-1", "key-1\n", "\tkey-1 \r\n"])
    def test_surrounding_whitespace_is_stripped(self, submitted):
        assert garmin_schema.GarminApiKeyLink(api_key=submitted).api_key.get_secret_value() == "key-1"

    @pytest.mark.parametrize("submitted", ["", "   ", "\n\t", "k" * 501])
    def test_a_key_blank_after_stripping_or_too_long_is_rejected(self, submitted):
        with pytest.raises(ValidationError):
            garmin_schema.GarminApiKeyLink(api_key=submitted)

    def test_a_key_of_the_longest_length_is_accepted_after_stripping(self):
        assert len(garmin_schema.GarminApiKeyLink(api_key=f" {'k' * 500} ").api_key.get_secret_value()) == 500

    def test_the_region_defaults_to_global(self):
        assert garmin_schema.GarminApiKeyLink(api_key="key").is_cn is False

    def test_the_key_does_not_appear_in_the_repr_or_a_dump(self):
        link = garmin_schema.GarminApiKeyLink(api_key="s3cret-key")

        assert "s3cret-key" not in repr(link)
        assert "s3cret-key" not in link.model_dump_json()

    @pytest.mark.parametrize("submitted", [" s3cret-key-" + "k" * 500, {"api_key": "s3cret-key"}])
    def test_a_refused_key_is_not_repeated_in_the_validation_error(self, submitted):
        with pytest.raises(ValidationError) as exc:
            garmin_schema.GarminApiKeyLink(api_key=submitted)

        assert "s3cret-key" not in str(exc.value)
