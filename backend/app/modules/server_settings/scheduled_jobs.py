"""Scheduled re-encryption of server-setting secrets after the FERNET_KEY list changes."""

import core.key_rotation as core_key_rotation
import modules.server_settings.service as server_settings_service

REENCRYPT_LOCK_NAME = "server_settings_reencrypt"

reencrypt_stored_secrets = core_key_rotation.reencrypt_job(server_settings_service.reencrypt_stored_secrets)
