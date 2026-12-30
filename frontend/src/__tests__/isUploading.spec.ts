import { describe, expect, it, vi } from 'vitest'

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityIngestionJob } from '@/features/upload/types'

import {
  useIsUploading,
  useUploadActivityFileMutation,
} from '@/features/upload/composables/useUpload'
import { uploadActivityFile } from '@/features/upload/services/upload'

vi.mock('@/features/upload/services/upload', () => ({
  uploadActivityFile: vi.fn<typeof uploadActivityFile>(),
}))

/** Runs a composable in a component of its own. */
function withSetup<T>(client: QueryClient, composable: () => T): T {
  let result: T | undefined
  mount(
    defineComponent({
      setup() {
        result = composable()
        return () => null
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } },
  )
  return result!
}

describe('useIsUploading', () => {
  it('tells one component that another is uploading, until the upload ends', async () => {
    let fail: (error: Error) => void = () => undefined
    vi.mocked(uploadActivityFile).mockReturnValue(
      new Promise<ActivityIngestionJob>((_resolve, reject) => {
        fail = reject
      }),
    )
    const client = new QueryClient()
    const isUploading = withSetup(client, useIsUploading)
    const mutation = withSetup(client, useUploadActivityFileMutation)
    expect(isUploading.value).toBe(false)

    mutation.mutate(new File(['<gpx/>'], 'ride.gpx'))
    await flushPromises()
    expect(isUploading.value).toBe(true)

    fail(new Error('refused'))
    await flushPromises()
    expect(isUploading.value).toBe(false)
  })
})
