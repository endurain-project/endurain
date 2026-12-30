/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** API base URL until the server reports its address, such as `http://localhost:8080/api/v1`. Defaults to same-origin. */
  readonly VITE_API_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

declare module '@fontsource-variable/inter'
