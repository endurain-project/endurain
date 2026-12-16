import { resolveAvatarUrl } from '@/features/auth/services/mappers'

import type { ActivityOwner } from '../types'
import type { Schemas } from '@/types'

/**
 * Wire shape of an activity owner: the public profile a signed-in viewer gets in the detail and the feeds,
 * or the name and photo an anonymous viewer of a shared link gets.
 */
type ActivityOwnerDto = Schemas['UserPublicRead'] | Schemas['UserSharedLinkRead']

/**
 * Maps a user DTO to the minimal owner identity shown in the activity header,
 * resolving the servable avatar URL from the stored photo path.
 *
 * @param dto - The user wire payload.
 * @returns The owner identity.
 */
export function mapActivityOwner(dto: ActivityOwnerDto): ActivityOwner {
  return {
    name: dto.name,
    avatarUrl: resolveAvatarUrl(dto.photo_path),
  }
}
