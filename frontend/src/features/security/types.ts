import type { Schemas } from '@/types'
import type { ClientApp } from '@/utils/clientApp'

/** Change-password request body (snake_case wire shape). */
export type PasswordChangeDto = Schemas['UserEditPassword']

/** Raw MFA status payload. */
export type MfaStatusDto = Schemas['MFAStatusRead']

/** Raw MFA setup payload (TOTP secret + QR image). */
export type MfaSetupDto = Schemas['MFASetupRead']

/** Enable-MFA request body. */
export type MfaEnableDto = Schemas['MFASetupRequest']

/** Disable-MFA request body. */
export type MfaDisableDto = Schemas['MFADisableRequest']

/** Regenerate-backup-codes request body. */
export type MfaBackupCodesDto = Schemas['MFABackupCodesRequest']

/** Raw backup-code status payload. */
export type BackupCodeStatusDto = Schemas['MFABackupCodeStatusRead']

/** Raw regenerated backup-codes payload. */
export type BackupCodesDto = Schemas['MFABackupCodesRead']

/** Step-up verification body shared by sensitive self-service actions. */
export type StepUpDto = Schemas['StepUpVerification']

/** Request body of an action that needs only a step-up verification. */
export type StepUpRequestDto = Schemas['StepUpRequest']

/** Email-change request body: the new address plus the step-up credentials. */
export type EmailChangeDto = Schemas['EmailChange']

/** Username-change request body: the new username plus the step-up credentials. */
export type UsernameChangeDto = Schemas['UsernameChange']

/** Profile payload the email-change request answers with. */
export type EmailChangeResultDto = Schemas['UserMe']

/** Raw session payload (snake_case wire shape). */
export type SecuritySessionDto = Schemas['UserSessionsRead']

/**
 * The clean inputs the change-password form collects. The MFA code is only
 * required when the account has MFA enabled; `revokeOtherSessions` signs out
 * every other device on success.
 */
export interface PasswordChangeInput {
  currentPassword: string
  newPassword: string
  mfaCode: string | null
  revokeOtherSessions: boolean
}

/** Whether the account currently has MFA (TOTP) enabled. */
export interface MfaStatus {
  enabled: boolean
}

/** The data needed to display a TOTP enrolment: the secret and a QR image. */
export interface MfaSetup {
  /** The base32 TOTP secret, shown for manual entry. */
  secret: string
  /** A ready-to-render `data:image/png;base64,...` QR code. */
  qrCode: string
}

/** A sensitive operation a step-up re-authentication authorises. */
export type StepUpAction = Schemas['StepUpAction']

/** Wire shape of the identity-provider re-authentication proof. */
export type IdpReauthDto = Schemas['IdpReauthProof']

/** Body that starts an identity-provider step-up. */
export type StepUpStartDto = Schemas['StepUpStartRequest']

/** Response of the step-up start endpoint. */
export type StepUpStartResultDto = Schemas['BrowserFlowStartRead']

/**
 * Proof of a fresh identity-provider sign-in.
 *
 * @property ticket - The single-use ticket the identity-provider callback returned.
 * @property codeVerifier - The PKCE verifier whose challenge started the step-up.
 */
export interface IdpReauth {
  ticket: string
  codeVerifier: string
}

/**
 * Credentials proving control of the account before a sensitive change.
 *
 * @property currentPassword - The current password, or `null` for SSO-only accounts.
 * @property mfaCode - A TOTP or backup code, or `null` when MFA is not enabled.
 * @property idpReauth - Fresh identity-provider sign-in proof, for accounts without a password.
 */
export interface StepUpInput {
  currentPassword: string | null
  mfaCode: string | null
  idpReauth?: IdpReauth | null
}

/**
 * Completes MFA enrolment: the first valid code plus the step-up password or sign-in proof.
 * `revokeOtherSessions` signs out every other device on success.
 */
export interface MfaEnableInput {
  mfaCode: string
  currentPassword: string | null
  idpReauth?: IdpReauth | null
  revokeOtherSessions: boolean
}

/** A step-up action plus whether it signs out every other device on success. */
export interface StepUpWithSessions {
  input: StepUpInput
  revokeOtherSessions: boolean
}

/** The remaining-backup-codes summary shown while MFA is enabled. */
export interface BackupCodeStatus {
  hasCodes: boolean
  total: number
  unused: number
  used: number
}

/** Freshly generated backup codes, shown once for the user to save. */
export interface BackupCodesResult {
  codes: string[]
  createdAt: string
}

/**
 * The clean, camel-cased session model used by the sessions card. Mapped from
 * {@link SecuritySessionDto} at the service boundary.
 *
 * @property id - Stable session identifier (also the revoke key).
 * @property ipAddress - The IP the session was last seen from.
 * @property deviceType - Coarse device class (desktop/mobile/…).
 * @property operatingSystem - OS family.
 * @property operatingSystemVersion - OS version.
 * @property browser - Browser family.
 * @property browserVersion - Browser version.
 * @property createdAt - When the session was created (ISO).
 * @property lastActivityAt - When the session was last active (ISO).
 * @property expiresAt - When the session expires (ISO).
 * @property app - The app the session was signed in with, as the app names itself.
 * @property appRedirectUri - Redirect address of the native app the session was signed in through, or null.
 * @property isCurrent - Whether this is the session the request is made from.
 */
export interface SecuritySession {
  id: string
  ipAddress: string
  deviceType: string
  operatingSystem: string
  operatingSystemVersion: string
  browser: string
  browserVersion: string
  createdAt: string
  lastActivityAt: string
  expiresAt: string
  app: ClientApp
  appRedirectUri: string | null
  isCurrent: boolean
}

/** Raw known-device payload (snake_case wire shape). */
export type KnownDeviceDto = Schemas['KnownDeviceRead']

/**
 * A device the user is known to sign in from, mapped from {@link KnownDeviceDto}.
 *
 * @property id - Device id (also the forget key).
 * @property browser - Browser of the last sign-in, or null for a device registered before it was recorded.
 * @property operatingSystem - Operating system of the last sign-in, or null as above.
 * @property deviceType - Device class of the last sign-in, or null as above.
 * @property createdAt - When the device was registered (ISO).
 * @property lastSeenAt - When the user last signed in from it (ISO).
 * @property isCurrent - Whether this request comes from the device.
 */
export interface KnownDevice {
  id: string
  browser: string | null
  operatingSystem: string | null
  deviceType: string | null
  createdAt: string
  lastSeenAt: string
  isCurrent: boolean
}

/** Raw linked identity-provider payload (snake_case wire shape). */
export type LinkedProviderDto = Schemas['IdentityProviderLinkRead']

/** Request body that starts linking an identity provider. */
export type IdentityProviderLinkStartDto = Schemas['IdentityProviderLinkStart']

/** A provider a user can link to (an enabled public provider). */
export type AvailableProvider = Schemas['IdentityProviderPublicRead']

/**
 * A clean linked identity-provider model for the security zone. Mapped from
 * {@link LinkedProviderDto} at the service boundary.
 *
 * @property id - The link record id.
 * @property idpId - The identity-provider id (used to unlink).
 * @property name - Provider display name, or `null`.
 * @property slug - Provider slug, or `null`.
 * @property icon - Provider icon key or URL, or `null`.
 * @property providerType - Provider protocol (oidc/oauth2/saml), or `null`.
 * @property subject - The user's subject id at the provider.
 * @property linkedAt - When the account was linked (ISO).
 * @property lastLogin - Last login via this provider (ISO), or `null`.
 */
export interface LinkedProvider {
  id: string
  idpId: string
  name: string | null
  slug: string | null
  icon: string | null
  iconUploaded: boolean
  providerType: string | null
  subject: string
  linkedAt: string
  lastLogin: string | null
}

/** Raw API-key payload (snake_case wire shape). */
export type ApiKeyDto = Schemas['UserApiKeyRead']

/** Raw create-API-key response, including the one-time raw `key`. */
export type ApiKeyCreatedDto = Schemas['UserApiKeyCreatedRead']

/** Create-API-key request body. */
export type ApiKeyCreateDto = Schemas['UserApiKeyCreate']

/** A permission an API key can be granted. */
export type ApiKeyScope = Schemas['ApiKeyScope']

/**
 * A clean, camel-cased API-key model for the security zone. Mapped from
 * {@link ApiKeyDto} at the service boundary.
 *
 * @property id - Stable key identifier (UUID; also the revoke/delete key).
 * @property name - User-friendly label.
 * @property keyPrefix - First characters of the key, shown for identification.
 * @property scopes - The granted scopes.
 * @property expiresAt - When the key expires (ISO).
 * @property lastUsedAt - When the key was last used (ISO), or `null`.
 * @property createdAt - When the key was created (ISO).
 * @property isActive - Whether the key is active (not revoked).
 */
export interface ApiKey {
  id: string
  name: string
  keyPrefix: string
  scopes: string[]
  expiresAt: string
  lastUsedAt: string | null
  createdAt: string
  isActive: boolean
}

/**
 * The clean inputs the create-API-key dialog collects. Step-up credentials are
 * required because minting a key is a persistent grant of account access.
 *
 * @property expiresAt - A `YYYY-MM-DD` date, or `null` for the longest lifetime the server allows.
 */
export interface ApiKeyCreateInput {
  name: string
  scopes: ApiKeyScope[]
  expiresAt: string | null
  currentPassword: string | null
  mfaCode: string | null
  idpReauth?: IdpReauth | null
}

/** The non-secret create-API-key form values kept across an identity-provider sign-in. */
export type ApiKeyDraft = Pick<ApiKeyCreateInput, 'name' | 'scopes' | 'expiresAt'>
