"""Scheduled re-encryption of integration secrets after the FERNET_KEY list changes."""

import core.key_rotation as core_key_rotation
import modules.users.users_integrations.service as user_integrations_service

REENCRYPT_LOCK_NAME = "users_integrations_reencrypt"

reencrypt_stored_secrets = core_key_rotation.reencrypt_job(user_integrations_service.reencrypt_stored_secrets)
