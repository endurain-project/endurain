"""The Garmin Connect module's scheduled work, declared by the module that owns it.

The re-encryption of the stored tokens after the FERNET_KEY list changes. The health pull is queued by health ingestion
and the activity pull by activity ingestion, for every linked user.
"""

import core.key_rotation as core_key_rotation
import modules.integrations.garmin.service as garmin_service

REENCRYPT_LOCK_NAME = "garmin_reencrypt"

reencrypt_stored_secrets = core_key_rotation.reencrypt_job(garmin_service.reencrypt_stored_secrets)
