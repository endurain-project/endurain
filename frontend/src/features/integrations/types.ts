import type { Schemas } from '@/types'
import type { StepUpInput } from '@/features/security/types'

/** Strava client-credentials body (snake_case wire shape). */
export type StravaClientDto = Schemas['StravaClientCredentials']

/** Strava authorization-code callback body (snake_case wire shape). */
export type StravaLinkDto = Schemas['StravaLinkRequest']
export type StravaStateDto = Schemas['StravaState']

/** Where a queued Strava gear sync or unlink is, as the status endpoint reports it. */
export type StravaSyncStatus = Schemas['StravaSyncStatus']

/** Garmin Connect login body. */
export type GarminLoginDto = Schemas['GarminLogin']

/** Garmin Connect personal API key link body. */
export type GarminApiKeyLinkDto = Schemas['GarminApiKeyLink']

/** Garmin Connect MFA-code body. */
export type GarminMfaDto = Schemas['MFARequest']

/** Where a Garmin Connect link attempt is, as the status endpoint reports it. */
export type GarminLinkStatus = Schemas['GarminLinkStatus']

/** Where a queued Garmin Connect gear sync or file download is, as the status endpoint reports it. */
export type GarminSyncStatus = Schemas['GarminSyncStatus']

/** Where a health sync of a provider is. */
export type HealthSyncStatus = Schemas['HealthSyncStatus']

/** A queued activity sync of a date range (`activity_refresh`), as `POST /garmin/activities` and `POST /strava/activities` answer it. */
export type ActivityRefreshJob = Schemas['ActivityIngestionJobRead']

/** The clean credentials the Strava connect dialog collects. */
export interface StravaClientInput {
  clientId: number
  clientSecret: string
}

/** The clean credentials the Garmin Connect login dialog collects. */
export interface GarminLoginInput {
  username: string
  password: string
  /** Whether to authenticate against Garmin's China region (connect.garmin.cn). */
  isCn: boolean
  /** The step-up that authorises the link. */
  stepUp: StepUpInput
}

/** The Garmin Connect personal API key the link dialog collects. */
export interface GarminApiKeyLinkInput {
  apiKey: string
  /** Whether the key belongs to a Garmin China account (connect.garmin.cn). */
  isCn: boolean
  /** The step-up that authorises the link. */
  stepUp: StepUpInput
}

/** An inclusive start/end date window, each formatted `YYYY-MM-DD`. */
export interface DateRange {
  startDate: string
  endDate: string
}
