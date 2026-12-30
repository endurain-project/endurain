"""User schema definitions for request and response models."""

import uuid
from datetime import datetime
from enum import Enum, StrEnum
from typing import Annotated, ClassVar, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationInfo,
    field_validator,
)

import core.job_status as core_job_status
import core.pagination as core_pagination
import core.partial_update as core_partial_update
import core.types as core_types
import modules.activities.activity.constants as activity_constants
import modules.auth.credentials.contracts as credentials_contracts
import modules.auth.oauth_state.constants as oauth_state_constants
import modules.auth.schema as auth_schema
import modules.server_settings.schema as server_settings_schema


class Gender(Enum):
    """User gender enumeration.

    Attributes:
        MALE: Male gender.
        FEMALE: Female gender.
        UNSPECIFIED: Unspecified or undisclosed gender.
    """

    MALE = "male"
    FEMALE = "female"
    UNSPECIFIED = "unspecified"


class Language(StrEnum):
    """Supported application languages.

    Attributes:
        CATALAN: Catalan (ca).
        CHINESE_SIMPLIFIED: Simplified Chinese (zh-Hans).
        CHINESE_TRADITIONAL: Traditional Chinese (zh-Hant).
        GERMAN: German (de).
        FRENCH: French (fr).
        GALICIAN: Galician (gl).
        ITALIAN: Italian (it).
        DUTCH: Dutch (nl).
        PORTUGUESE: Portuguese (pt-PT).
        SLOVENIAN: Slovenian (sl).
        SWEDISH: Swedish (sv).
        SPANISH: Spanish (es).
        ENGLISH: English (en).
        POLISH: Polish (pl).
        TURKISH: Turkish (tr).
        UKRAINIAN: Ukrainian (uk).
        ROMANIAN: Romanian (ro).
        NORWEGIAN: Norwegian Bokmål (nb).
        DANISH: Danish (da).
        FINNISH: Finnish (fi).
        CZECH: Czech (cs).
        GREEK: Greek (el).
        HUNGARIAN: Hungarian (hu).
        BULGARIAN: Bulgarian (bg).
        CROATIAN: Croatian (hr).
        SERBIAN: Serbian (sr).
        SLOVAK: Slovak (sk).
        LITHUANIAN: Lithuanian (lt).
        LATVIAN: Latvian (lv).
        ESTONIAN: Estonian (et).
    """

    CATALAN = "ca"
    CHINESE_SIMPLIFIED = "zh-Hans"
    CHINESE_TRADITIONAL = "zh-Hant"
    GERMAN = "de"
    FRENCH = "fr"
    GALICIAN = "gl"
    ITALIAN = "it"
    DUTCH = "nl"
    PORTUGUESE = "pt-PT"
    SLOVENIAN = "sl"
    SWEDISH = "sv"
    SPANISH = "es"
    ENGLISH = "en"
    POLISH = "pl"
    TURKISH = "tr"
    UKRAINIAN = "uk"
    ROMANIAN = "ro"
    NORWEGIAN = "nb"
    DANISH = "da"
    FINNISH = "fi"
    CZECH = "cs"
    GREEK = "el"
    HUNGARIAN = "hu"
    BULGARIAN = "bg"
    CROATIAN = "hr"
    SERBIAN = "sr"
    SLOVAK = "sk"
    LITHUANIAN = "lt"
    LATVIAN = "lv"
    ESTONIAN = "et"


class WeekDay(Enum):
    """Days of the week enumeration.

    Attributes:
        SUNDAY: Sunday.
        MONDAY: Monday.
        TUESDAY: Tuesday.
        WEDNESDAY: Wednesday.
        THURSDAY: Thursday.
        FRIDAY: Friday.
        SATURDAY: Saturday.
    """

    SUNDAY = "sunday"
    MONDAY = "monday"
    TUESDAY = "tuesday"
    WEDNESDAY = "wednesday"
    THURSDAY = "thursday"
    FRIDAY = "friday"
    SATURDAY = "saturday"


class DateFormat(StrEnum):
    """How a user reads dates, written in numbers so every language shows them alike.

    Attributes:
        DAY_FIRST: 28/12/2026.
        MONTH_FIRST: 12/28/2026.
        ISO: 2026-12-28.
    """

    DAY_FIRST = "day_first"
    MONTH_FIRST = "month_first"
    ISO = "iso"


class TimeFormat(StrEnum):
    """The clock a user reads times on.

    Attributes:
        TWELVE_HOUR: 2:30 PM.
        TWENTY_FOUR_HOUR: 14:30.
    """

    TWELVE_HOUR = "12_hour"
    TWENTY_FOUR_HOUR = "24_hour"


class UserAccessType(StrEnum):
    """User access level enumeration.

    Attributes:
        REGULAR: Standard user access.
        ADMIN: Administrative access.
    """

    REGULAR = "regular"
    ADMIN = "admin"


def normalize_access_type(access_type: UserAccessType | str) -> str:
    """Return the string value of an access type.

    Accepts either a :class:`UserAccessType` enum member or its raw
    string value and always returns the plain string form (e.g.
    ``"admin"`` or ``"regular"``).

    Args:
        access_type: A ``UserAccessType`` member or its string value.

    Returns:
        The access type as a plain string.
    """
    return access_type.value if isinstance(access_type, UserAccessType) else access_type


#: Field types shared by every shape that takes an account's name, username, email address or new password.
UserName = Annotated[StrictStr, Field(min_length=1, max_length=250, description="User's full name")]
UserRequestName = Annotated[core_types.DisplayName, Field(description="User's full name")]
UserUsername = Annotated[
    StrictStr,
    Field(
        min_length=1,
        max_length=250,
        pattern=r"^[a-zA-Z0-9._-]+$",
        description="Unique username (alphanumeric, dots, hyphen, underscore)",
    ),
]
UserEmail = Annotated[EmailStr, Field(max_length=250, description="User's email address")]
UserPassword = Annotated[
    StrictStr, Field(max_length=credentials_contracts.PASSWORD_MAX_LENGTH, description="User's password")
]


#: Shortest and tallest height, in centimeters, a client may set.
MIN_HEIGHT_CM = 50
MAX_HEIGHT_CM = 272


def _realistic_height(value: int, info: ValidationInfo) -> int:
    """Refuse a height outside the realistic range, passing data re-applied from storage through.

    Args:
        value: The submitted height in centimeters.
        info: Pydantic's validation info, whose context may mark stored data.

    Returns:
        The height, unchanged.

    Raises:
        ValueError: When the height is outside ``MIN_HEIGHT_CM`` to ``MAX_HEIGHT_CM``.
    """
    if info.context and info.context.get(core_types.STORED_CONTEXT):
        return value
    if not MIN_HEIGHT_CM <= value <= MAX_HEIGHT_CM:
        raise ValueError(f"Height must be between {MIN_HEIGHT_CM} and {MAX_HEIGHT_CM} cm")
    return value


#: A height a client sends: stored heights keep the wider 1 to 300 cm they were saved under.
UserRequestHeight = Annotated[
    StrictInt,
    Field(ge=1, le=300, description="Height in centimeters"),
    AfterValidator(_realistic_height),
]


_ACTIVITY_DETAIL_DAYS_DESCRIPTION = (
    "Days back the detail of the user's activities is served: 0 sets no limit, null follows the server default"
)
_HEALTH_DETAIL_DAYS_DESCRIPTION = (
    "Days back the user's health data is served: 0 sets no limit, null follows the server default"
)
_MEDIA_QUOTA_BYTES_DESCRIPTION = (
    "Bytes the user's activity media may take: 0 sets no limit, null follows the server default"
)
_BULK_IMPORT_ALLOWED_DESCRIPTION = "Whether the user may import history in bulk; null follows the server default"


class UserBase(BaseModel):
    """Base users schema with common fields.

    Attributes:
        name: User's full name (1-250 chars).
        username: Unique username (1-250 chars, alphanumeric
            and dots).
        email: User's email address (max 250 chars).
        city: User's city (max 250 chars).
        birthdate: User's birthdate.
        preferred_language: Preferred language.
        gender: User's gender.
        units: User units (metric, imperial).
        weight_units: Weight units override (metric - kg, imperial - lb);
            null follows units.
        height: User's height in centimeters (1-300).
        first_day_of_week: First day of the week.
        date_format: Date format; null follows the language.
        time_format: Time format; null follows the language.
        currency: User currency (euro, dollar, pound).
        timezone: IANA timezone the athlete lives in.
    """

    name: UserName
    username: UserUsername
    email: UserEmail
    city: StrictStr | None = Field(
        default=None,
        max_length=250,
        description="User's city",
    )
    birthdate: core_types.RecordDate | None = Field(
        default=None,
        description="User's birthdate",
    )
    preferred_language: Language = Field(
        default=Language.ENGLISH,
        description="Preferred language",
    )
    gender: Gender = Field(
        default=Gender.UNSPECIFIED,
        description="User's gender",
    )
    units: server_settings_schema.Units = Field(
        default=server_settings_schema.Units.METRIC,
        description="User units (metric, imperial)",
    )
    weight_units: server_settings_schema.Units | None = Field(
        default=None,
        description="Weight units override (metric - kg, imperial - lb), follows 'units' when null",
    )
    height: StrictInt | None = Field(
        default=None,
        ge=1,
        le=300,
        description="Height in centimeters",
    )
    first_day_of_week: WeekDay = Field(
        default=WeekDay.MONDAY,
        description="First day of the week",
    )
    date_format: DateFormat | None = Field(
        default=None,
        description="Date format (day_first, month_first, iso), follows the language when null",
    )
    time_format: TimeFormat | None = Field(
        default=None,
        description="Time format (12_hour, 24_hour), follows the language when null",
    )
    currency: server_settings_schema.Currency = Field(
        default=server_settings_schema.Currency.EURO,
        description="User currency (euro, dollar, pound)",
    )
    timezone: core_types.IanaTimezone | None = Field(
        default=None,
        max_length=250,
        description=(
            "IANA timezone the athlete lives in. Used as the fallback for activities "
            "imported without a GPS track, which would otherwise inherit the server's "
            "timezone. Null means not set."
        ),
    )

    # A default is validated too, so an enum default is stored as its value ("en"), not as the member a driver
    # would write by name ("ENGLISH").
    model_config = ConfigDict(use_enum_values=True, validate_default=True)


class User(UserBase):
    """Complete users schema with administrative fields.

    Note:
        ``mfa_secret`` is intentionally NOT part of any API-facing
        schema. It lives only on the SQLAlchemy model and is
        accessed directly by MFA verification utilities. Including
        it in a Pydantic schema would risk leaking the encrypted
        seed through responses, exports, logs, or future
        ``model_dump`` callers.

    Attributes:
        access_type: User access level.
        active: Whether the user is active.
        email_verified: Whether email is verified.
    """

    access_type: UserAccessType = Field(
        ...,
        description="User access level",
    )
    active: StrictBool = Field(
        ...,
        description="Whether the user is active",
    )
    email_verified: StrictBool = Field(
        default=False,
        description="Whether email is verified",
    )

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
        use_enum_values=True,
    )


class UserRead(User):
    """Users schema for read operations.

    Attributes:
        mfa_enabled: Whether MFA is enabled.
        pending_admin_approval: Whether pending admin approval.
        id: User ID.
        photo_path: Servable URL of the user's photo, resolved from the stored storage key.
        external_auth_count: Number of external auth providers.
        pending_email: Address awaiting confirmation, which replaces ``email`` once confirmed.
        pending_email_expires_at: When the confirmation link for ``pending_email`` expires.
        deletion_requested_at: When the account was queued for deletion, ``None`` when no deletion is queued.
        activity_detail_days: Days back the user's activity detail is served: 0 for no limit, ``None`` for the server
            default.
        health_detail_days: Days back the user's health data is served: 0 for no limit, ``None`` for the server default.
        media_quota_bytes: Bytes the user's activity media may take: 0 for no limit, ``None`` for the server default.
        bulk_import_allowed: Whether the user may import in bulk, ``None`` for the server default.
    """

    mfa_enabled: StrictBool = Field(
        default=False,
        description="Whether MFA is enabled",
    )
    pending_admin_approval: StrictBool = Field(
        default=False,
        description="Whether pending admin approval",
    )
    id: uuid.UUID = Field(
        ...,
        description="User ID",
    )
    photo_path: StrictStr | None = Field(
        default=None,
        max_length=500,
        description="Servable URL of the user's photo",
    )
    external_auth_count: StrictInt = Field(
        default=0,
        ge=0,
        description="Number of external auth providers linked",
    )
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter, also sent as the ETag")
    pending_email: EmailStr | None = Field(
        default=None, description="Email address awaiting confirmation, which replaces the current one once confirmed"
    )
    pending_email_expires_at: datetime | None = Field(
        default=None, description="When the confirmation link for the pending email address expires"
    )
    deletion_requested_at: datetime | None = Field(
        default=None, description="When the account was queued for deletion; null when no deletion is queued"
    )
    activity_detail_days: server_settings_schema.DetailDays | None = Field(
        default=None, description=_ACTIVITY_DETAIL_DAYS_DESCRIPTION
    )
    health_detail_days: server_settings_schema.DetailDays | None = Field(
        default=None, description=_HEALTH_DETAIL_DAYS_DESCRIPTION
    )
    media_quota_bytes: server_settings_schema.MediaQuotaBytes | None = Field(
        default=None, description=_MEDIA_QUOTA_BYTES_DESCRIPTION
    )
    bulk_import_allowed: StrictBool | None = Field(default=None, description=_BULK_IMPORT_ALLOWED_DESCRIPTION)


class UserPublicRead(BaseModel):
    """What any signed-in viewer may learn about a user.

    A deliberate subset of :class:`UserRead`: no email, birthdate, access level or account
    state, so a lookup cannot be used to harvest personal data or to probe who is an admin.

    Attributes:
        id: User ID.
        name: User's full name.
        username: Unique username.
        city: User's city.
        photo_path: Servable URL of the user's photo.
    """

    id: uuid.UUID = Field(..., description="User ID")
    name: StrictStr = Field(..., description="User's full name")
    username: StrictStr = Field(..., description="Unique username")
    city: StrictStr | None = Field(default=None, description="User's city")
    photo_path: StrictStr | None = Field(default=None, description="Servable URL of the user's photo")

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class UserSharedLinkRead(BaseModel):
    """What an anonymous viewer of a shared link may learn about its owner: the name and the photo.

    A subset of :class:`UserPublicRead`: no id, username or city, so a public link does not tell a stranger
    which account posted it or where its owner lives.

    Attributes:
        name: User's full name.
        photo_path: Servable URL of the user's photo.
    """

    name: StrictStr = Field(..., description="User's full name")
    photo_path: StrictStr | None = Field(default=None, description="Servable URL of the user's photo")

    model_config = ConfigDict(from_attributes=True, extra="forbid")


#: One page of public user projections, as a search returns them.
UserPublicPage = core_pagination.Page[UserPublicRead]


class UserMe(UserRead):
    """Extended users schema for current user profile.

    Includes privacy settings and integration status.

    Attributes:
        privacy_settings_version: Version of the privacy settings, for ``If-Match``.
        is_strava_linked: Strava integration status.
        strava_revoked_at: When Strava refused the refresh token, ``None`` while access is intact.
        strava_data_deletion_at: When the user's Strava data is deleted unless they relink, ``None`` while
            access is intact.
        is_garminconnect_linked: Garmin Connect status.
        garminconnect_link_method: How Garmin Connect is linked, ``None`` while it is not.
        default_activity_visibility: Default visibility level.
        hide_activity_start_time: Hide start time setting.
        hide_activity_location: Hide location setting.
        hide_activity_map: Hide map setting.
        hide_activity_hr: Hide heart rate setting.
        hide_activity_calories: Hide calories setting.
        hide_activity_power: Hide power setting.
        hide_activity_cadence: Hide cadence setting.
        hide_activity_elevation: Hide elevation setting.
        hide_activity_speed: Hide speed setting.
        hide_activity_pace: Hide pace setting.
        hide_activity_laps: Hide laps setting.
        hide_activity_workout_sets_steps: Hide workout
            sets/steps.
        hide_activity_gear: Hide gear setting.
        hide_activity_photos: Hide photos setting.
        discoverable: Whether other users can find the user in username search.
        goal_completions_shared: Whether others see which activities completed a goal.
        streak_shared: Whether others see the weekly streak on the profile.
        has_local_password: Whether the account has a local
            password (False for an account with no password).
    """

    privacy_settings_version: StrictInt | None = Field(
        default=None, description="Version of the privacy settings, sent back in If-Match when they are edited"
    )
    is_strava_linked: StrictBool | None = Field(default=None, description="Whether Strava is linked")
    strava_revoked_at: datetime | None = Field(
        default=None, description="When Strava access ended because the user revoked it on Strava"
    )
    strava_data_deletion_at: datetime | None = Field(
        default=None, description="When Strava-synced activities and gear are deleted unless Strava is relinked"
    )
    is_garminconnect_linked: StrictBool | None = Field(default=None, description="Whether Garmin Connect is linked")
    garminconnect_link_method: Literal["password", "personal_api_key"] | None = Field(
        default=None, description="How Garmin Connect is linked; null when not linked"
    )
    default_activity_visibility: activity_constants.ActivityVisibility | None = Field(
        default=None, description="Default activity visibility"
    )
    hide_activity_start_time: StrictBool | None = Field(default=None, description="Hide activity start time")
    hide_activity_location: StrictBool | None = Field(default=None, description="Hide activity location")
    hide_activity_map: StrictBool | None = Field(default=None, description="Hide activity map")
    hide_activity_hr: StrictBool | None = Field(default=None, description="Hide activity heart rate")
    hide_activity_calories: StrictBool | None = Field(default=None, description="Hide activity calories")
    hide_activity_power: StrictBool | None = Field(default=None, description="Hide activity power")
    hide_activity_cadence: StrictBool | None = Field(default=None, description="Hide activity cadence")
    hide_activity_elevation: StrictBool | None = Field(default=None, description="Hide activity elevation")
    hide_activity_speed: StrictBool | None = Field(default=None, description="Hide activity speed")
    hide_activity_pace: StrictBool | None = Field(default=None, description="Hide activity pace")
    hide_activity_laps: StrictBool | None = Field(default=None, description="Hide activity laps")
    hide_activity_workout_sets_steps: StrictBool | None = Field(
        default=None, description="Hide activity workout sets and steps"
    )
    hide_activity_gear: StrictBool | None = Field(default=None, description="Hide activity gear")
    hide_activity_photos: StrictBool | None = Field(default=None, description="Hide activity photos")
    discoverable: StrictBool | None = Field(default=None, description="Appear in other users' username search")
    goal_completions_shared: StrictBool | None = Field(
        default=None, description="Show others which activities completed a goal"
    )
    streak_shared: StrictBool | None = Field(default=None, description="Show others the weekly streak on the profile")
    has_local_password: StrictBool = Field(
        ...,
        description=(
            "Whether the account has a local password set. False"
            " means the account has no password; its step-up proves a"
            " fresh sign-in with an identity provider instead of a"
            " password. The raw password hash is never exposed; only"
            " this derived boolean is returned."
        ),
    )


class UserSignup(BaseModel):
    """Users schema for a public sign-up request: only what an account needs.

    The rest of the profile starts from the ``UserBase`` defaults and is edited after signing in.

    Attributes:
        name: User's full name (1-250 chars).
        username: Unique username (1-250 chars, alphanumeric and dots).
        email: User's email address (max 250 chars).
        password: User's password; the account's password policy applies. Absent when the password is chosen at
            email verification.
        preferred_language: Language of the account's emails and interface.
    """

    name: UserRequestName
    username: UserUsername
    email: UserEmail
    password: UserPassword | None = None
    preferred_language: Language = Field(
        default=Language.ENGLISH,
        description="Preferred language",
    )

    model_config = ConfigDict(use_enum_values=True, validate_default=True, extra="forbid")


class UserCreate(User):
    """Users schema for admin user creation.

    Attributes:
        password: User's password (the account's password policy applies). Absent when the account is invited to
            choose its own, which needs mail and an active account.
    """

    name: UserRequestName
    height: UserRequestHeight | None = None
    password: UserPassword | None = None

    @field_validator("password")
    @classmethod
    def _inactive_account_needs_password(cls, value: str | None, info: ValidationInfo) -> str | None:
        """Refuse an account with neither a password nor an active state, which an invitation cannot activate.

        Args:
            value: The submitted password.
            info: Pydantic's validation info, holding the fields validated before the password.

        Returns:
            The password, unchanged.

        Raises:
            ValueError: When there is no password and the account is inactive.
        """
        if value is None and info.data.get("active") is False:
            raise ValueError("An inactive account needs a password, because an invitation cannot activate it")
        return value


class UserAdminCreate(UserCreate):
    """An administrator's creation of a user, the body of ``POST /users``.

    Attributes:
        step_up: The administrator's own step-up verification. Required when the new account is an
            administrator's; it is never a user field.
    """

    step_up: auth_schema.StepUpVerification | None = Field(
        default=None,
        description="The administrator's step-up verification, required to create an administrator account",
    )

    def to_create(self) -> UserCreate:
        """Return the user fields of the request, without the step-up.

        Returns:
            The user as a :class:`UserCreate`.
        """
        return UserCreate.model_validate(self.model_dump(exclude={"step_up"}))


class FirstAdminCreate(BaseModel):
    """The only fields a caller supplies when the first administrator is created.

    The access level and account state are not here: the users service sets them.

    Attributes:
        name: User's full name.
        username: Unique username.
        email: User's email address.
        password: User's password (the administrator password policy applies).
    """

    name: UserRequestName
    username: UserUsername
    email: UserEmail
    password: UserPassword

    model_config = ConfigDict(extra="forbid")


class UserEditPassword(BaseModel):
    """Schema for password update operations (self-service).

    Requires the caller's step-up verification, in ``step_up``, before the new password is accepted. This
    prevents a stolen in-memory access token from being parlayed into permanent account takeover.

    Attributes:
        password: New password (the account's password policy applies).
        revoke_other_sessions: Whether to sign out the user's other sessions after the change.
        step_up: The caller's step-up verification: the current password and, when MFA is enabled, an MFA code.
    """

    password: StrictStr = Field(
        ...,
        max_length=credentials_contracts.PASSWORD_MAX_LENGTH,
        description="New password",
    )
    revoke_other_sessions: StrictBool = Field(
        default=True,
        description=(
            "After the password change, all of the user's other sessions "
            "(keeping the current one) are revoked unless the client sends false."
        ),
    )
    step_up: auth_schema.StepUpVerification = Field(
        ..., description="Step-up verification, required to change the password"
    )

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
    )


class UserAdminEditPassword(BaseModel):
    """Schema for admin password reset operations.

    Setting another user's password needs the ``users:write`` scope and the administrator's own step-up
    verification, not the target user's current password. Self-service password changes must use
    :class:`UserEditPassword` instead.

    Attributes:
        password: New password (the account's password policy applies).
        step_up: The administrator's own step-up verification.
    """

    password: StrictStr = Field(
        ...,
        max_length=credentials_contracts.PASSWORD_MAX_LENGTH,
        description="New password",
    )
    step_up: auth_schema.StepUpVerification = Field(
        ..., description="The administrator's step-up verification, required to set another user's password"
    )

    model_config = ConfigDict(extra="forbid")


class UserPhotoRead(BaseModel):
    """The photo a user has after an upload.

    Attributes:
        photo_path: Servable URL of the user's photo, or None when none is stored.
    """

    photo_path: StrictStr | None = Field(default=None, description="Servable URL of the user's photo")


class IdentityProviderLinkStart(BaseModel):
    """Start linking an identity provider to the signed-in user's account, authorised by step-up verification.

    Attributes:
        redirect: Frontend return path after linking (a relative path or a configured native-app address).
        code_challenge: S256 challenge of a PKCE verifier a native app keeps until it completes the link.
        revoke_other_sessions: Whether to sign out the user's other sessions once the link completes.
        step_up: The caller's step-up verification.
    """

    redirect: StrictStr | None = Field(
        default=None,
        min_length=1,
        max_length=oauth_state_constants.REDIRECT_MAX_LENGTH,
        description="Frontend return path after linking (relative path or a configured native-app address)",
    )
    code_challenge: StrictStr | None = Field(
        default=None,
        min_length=43,
        max_length=128,
        description="PKCE S256 challenge, required with a native-app redirect and refused with any other",
    )
    revoke_other_sessions: StrictBool = Field(
        default=True,
        description=(
            "When the link completes, all of the user's other sessions "
            "(keeping the current one) are revoked unless the client sends false."
        ),
    )
    step_up: auth_schema.StepUpVerification = Field(
        ..., description="Step-up verification, required to link an identity provider"
    )

    model_config = ConfigDict(extra="forbid")


class EmailChange(BaseModel):
    """Self-service email change, authorised by step-up verification.

    Attributes:
        email: The new email address.
        revoke_other_sessions: Whether to sign out the user's other sessions after the change.
        step_up: The caller's step-up verification.
    """

    email: EmailStr = Field(..., max_length=250, description="The new email address")
    revoke_other_sessions: StrictBool = Field(
        default=True,
        description=(
            "After the email change, all of the user's other sessions "
            "(keeping the current one) are revoked unless the client sends false."
        ),
    )
    step_up: auth_schema.StepUpVerification = Field(
        ..., description="Step-up verification, required to change the email address"
    )

    model_config = ConfigDict(extra="forbid")


class UsernameChange(BaseModel):
    """Self-service username change, authorised by step-up verification.

    Attributes:
        username: The new username.
        revoke_other_sessions: Whether to sign out the user's other sessions after the change.
        step_up: The caller's step-up verification.
    """

    username: UserUsername
    revoke_other_sessions: StrictBool = Field(
        default=True,
        description=(
            "After the username change, all of the user's other sessions "
            "(keeping the current one) are revoked unless the client sends false."
        ),
    )
    step_up: auth_schema.StepUpVerification = Field(
        ..., description="Step-up verification, required to change the username"
    )

    model_config = ConfigDict(extra="forbid")


class ProfileUpdate(core_partial_update.NotClearable, BaseModel):
    """Schema for self-service profile updates.

    Strict allow-list of fields the authenticated user is
    permitted to change on their own account. Administrative
    fields (``access_type``, ``active``, ``mfa_enabled``,
    ``mfa_secret``, ``email_verified``,
    ``pending_admin_approval``) are intentionally excluded —
    accepting them here would allow self-service privilege
    escalation through mass assignment.

    Attributes:
        name: User's full name.
        city: User's city.
        birthdate: User's birthdate.
        preferred_language: Preferred application language.
        gender: User's gender.
        units: Preferred unit system.
        weight_units: Preferred weight units, independent of units; null follows units.
        height: User's height in centimeters.
        first_day_of_week: First day of the week.
        date_format: Date format; null follows the language.
        time_format: Time format; null follows the language.
        currency: Preferred currency.
        timezone: IANA timezone the athlete lives in.

    Note:
        ``email`` is deliberately absent. It is the address password resets go to, so changing
        it needs fresh proof of identity and is :class:`EmailChange`. ``username`` is deliberately absent
        for the same reason: it is the sign-in name, so changing it is :class:`UsernameChange`.

        ``photo_path`` is deliberately absent. The photo is a
        server-issued storage key written only by the upload and
        delete endpoints, so accepting it here would let a caller
        repoint their avatar at another user's blob.
    """

    not_clearable: ClassVar[tuple[str, ...]] = (
        "name",
        "preferred_language",
        "gender",
        "units",
        "first_day_of_week",
        "currency",
    )

    name: core_types.DisplayName | None = None
    city: StrictStr | None = Field(default=None, max_length=250)
    birthdate: core_types.RecordDate | None = None
    preferred_language: Language | None = None
    gender: Gender | None = None
    units: server_settings_schema.Units | None = None
    weight_units: server_settings_schema.Units | None = None
    height: UserRequestHeight | None = None
    first_day_of_week: WeekDay | None = None
    date_format: DateFormat | None = None
    time_format: TimeFormat | None = None
    currency: server_settings_schema.Currency | None = None
    timezone: core_types.IanaTimezone | None = Field(default=None, max_length=250)

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
        use_enum_values=True,
    )


class UserEdit(ProfileUpdate):
    """Users schema for an administrative edit, a partial one: a field left out is kept.

    The profile fields a user may edit, plus the ones only an administrator sets. The stored columns of a user and
    nothing a read adds: ``id`` is the path, and ``external_auth_count``, the photo URL and the pending email
    change are derived. ``mfa_enabled`` and ``pending_admin_approval`` are read-only projections and are not
    fields. A name already stored is re-applied as it is, even if it would not pass as new input. A writer that
    re-applies a whole user sends every field but the account limits, as :meth:`from_read` does.

    Attributes:
        username: Unique username.
        email: User's email address.
        access_type: User access level.
        active: Whether the user is active.
        email_verified: Whether email is verified.
        activity_detail_days: Days back the user's activity detail is served: 0 for no limit, ``None`` for the server
            default.
        health_detail_days: Days back the user's health data is served: 0 for no limit, ``None`` for the server default.
        media_quota_bytes: Bytes the user's activity media may take: 0 for no limit, ``None`` for the server default.
        bulk_import_allowed: Whether the user may import in bulk, ``None`` for the server default.
    """

    not_clearable: ClassVar[tuple[str, ...]] = (
        *ProfileUpdate.not_clearable,
        "username",
        "email",
        "access_type",
        "active",
        "email_verified",
    )

    username: UserUsername | None = Field(
        default=None, description="Unique username (alphanumeric, dots, hyphen, underscore)"
    )
    email: UserEmail | None = Field(default=None, description="User's email address")
    access_type: UserAccessType | None = Field(default=None, description="User access level")
    active: StrictBool | None = Field(default=None, description="Whether the user is active")
    email_verified: StrictBool | None = Field(default=None, description="Whether email is verified")
    activity_detail_days: server_settings_schema.DetailDays | None = Field(
        default=None, description=_ACTIVITY_DETAIL_DAYS_DESCRIPTION
    )
    health_detail_days: server_settings_schema.DetailDays | None = Field(
        default=None, description=_HEALTH_DETAIL_DAYS_DESCRIPTION
    )
    media_quota_bytes: server_settings_schema.MediaQuotaBytes | None = Field(
        default=None, description=_MEDIA_QUOTA_BYTES_DESCRIPTION
    )
    bulk_import_allowed: StrictBool | None = Field(default=None, description=_BULK_IMPORT_ALLOWED_DESCRIPTION)

    @classmethod
    def from_read(cls, user: UserRead) -> UserEdit:
        """Build the edit that re-applies a user as stored, for a caller that changes a few fields.

        The account limits are left out, so such a caller never undoes a change an administrator makes meanwhile.

        Args:
            user: The user as read, usually with the changes already applied.

        Returns:
            The same user as an edit.
        """
        return cls.model_validate(
            user.model_dump(
                exclude={
                    "id",
                    "mfa_enabled",
                    "pending_admin_approval",
                    "photo_path",
                    "external_auth_count",
                    "version",
                    "pending_email",
                    "pending_email_expires_at",
                    "deletion_requested_at",
                    "activity_detail_days",
                    "health_detail_days",
                    "media_quota_bytes",
                    "bulk_import_allowed",
                }
            ),
            context={core_types.STORED_CONTEXT: True},
        )


class UserAdminEdit(UserEdit):
    """An administrator's edit of another user, the body of ``PATCH /users/{user_id}``.

    Attributes:
        step_up: The administrator's own step-up verification. Required when the edit changes the email,
            the access type, the active flag, the username or the email-verified flag; it is never a user field.
    """

    step_up: auth_schema.StepUpVerification | None = Field(
        default=None,
        description=(
            "The administrator's step-up verification, required to change the email, access type, active flag, "
            "username or email-verified flag"
        ),
    )

    def to_edit(self) -> UserEdit:
        """Return the user fields of the request, without the step-up.

        Returns:
            The edit as a :class:`UserEdit`, with the same fields set.
        """
        return UserEdit.model_validate(self.model_dump(exclude={"step_up"}, exclude_unset=True))


class UserDeletionStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued account deletion is."""

    kind: Literal["user_deletion"]
