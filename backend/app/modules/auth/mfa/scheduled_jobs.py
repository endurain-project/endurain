"""Scheduled re-encryption of MFA secrets after the FERNET_KEY list changes."""

import core.key_rotation as core_key_rotation
import modules.auth.mfa.service as mfa_service

REENCRYPT_LOCK_NAME = "auth_mfa_reencrypt"

reencrypt_stored_secrets = core_key_rotation.reencrypt_job(mfa_service.reencrypt_stored_secrets)
