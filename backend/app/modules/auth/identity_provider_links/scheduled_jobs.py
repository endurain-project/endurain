"""Scheduled re-encryption of identity-provider refresh tokens after the FERNET_KEY list changes."""

import core.key_rotation as core_key_rotation
import modules.auth.identity_provider_links.service as identity_links_service

REENCRYPT_LOCK_NAME = "auth_identity_provider_links_reencrypt"

reencrypt_stored_secrets = core_key_rotation.reencrypt_job(identity_links_service.reencrypt_stored_secrets)
