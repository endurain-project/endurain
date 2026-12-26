# Frontend architecture

## Feature module layout

- `src/features/<feature>/components|composables|services|stores|views|utils` plus `types.ts`.
- Reference implementations: `features/auth` (full module), `features/health` (TanStack CRUD with dialogs), `features/followers` (small module).
- A page (`views/`) may combine any features; only the router loads it.
- Every other file may use another feature, but features never depend on each other in a circle (`src/__tests__/featureBoundaries.spec.ts` checks these rules and names the shortest circle).
- Shared code (`src/` outside `features/`) uses no feature; only the app shell does: `main.ts`, `App.vue`, `src/router`, `src/views` and `src/components/layout`.
- Of a feature, only the pages may use the app shell; what the shell gives another component comes through a slot (`LocaleSwitcher` in the screens `App.vue` shows instead of the app).
- To break a circle, move the file to the feature it is about, move what belongs to no feature to `src/components`, `src/composables`, `src/utils` or `src/types`, or give the component a slot that the page fills.
- What several features need of the signed-in user lives in `features/auth` (`useCurrentUser`, `useProfileQuery`).

## Server state (the canonical pattern)

1. Service function in `features/<f>/services/<domain>.ts`: `apiFetch` plus a mapper from the DTO to a clean model.
2. Key factory entry in `src/services/queryKeys.ts`: `all()` is the broad prefix, `list(filters)` and `detail(id)` narrow from it.
3. Composable `useXxxQuery()` calling `useQuery` with the service function and the key factory.
4. View or component consumes the composable; it never calls `fetch`/`apiFetch` and never copies server data into Pinia.

Lists:
- A list a screen shows whole is read with `fetchAllPages` (or `fetchAllPageEnvelopes` when fields beside `items` are needed) from `src/services/pagination.ts`, which asks for full pages and follows `next` to the end. Never read one page of the maximum size and stop.
- A list filtered by a field is filtered by the server; a service never drops rows from a page, so the page and its `total` stay in step.

Writes:
- Use `useInvalidatingMutation` so the affected domain's keys are invalidated.
- Optimistic updates snapshot in `onMutate`, roll back in `onError`, invalidate in `onSettled` (reference: `useMarkNotificationReadMutation`).
- A write to a versioned resource maps `version` through `rowVersion` and sends `ifMatchHeaders(version)` (`src/services/ifMatch.ts`); never `*`. On 412 refetch and show the conflict; a 428 is a bug.
- Seed or invalidate `queryKeys.currentUser()` when a profile change must propagate everywhere.

## Typed API client

- `src/types/api.generated.ts` is generated from the backend OpenAPI schema and committed.
- Regenerate with `npm run gen:api` (set `ENDURAIN_OPENAPI_SOURCE` to a backend `openapi.json` or URL) after any backend API change.
- Derive DTO types with `Schemas` in `src/types/index.ts` so contract changes become compile errors.
- Review the generated diff; an unexpected change means the backend contract moved.

## Errors

- `apiFetch` throws `HttpError(status, statusText, detail, type, requestId)`.
- Branch on `error.type` (e.g. `urn:endurain:error:conflict`), because two 409s share a status.
- Show a friendly translated message; surface `requestId` only where support needs it.
- Never render raw error objects or stack traces.

## Client state, composables, config

- Keep tokens in HTTP-only cookies, never `localStorage` or `sessionStorage`.

- Pinia setup stores for UI/client state only.
- Shared composables: `useForm`, `useToasts`, `useTheme`, `useListPagination`, `useInfiniteScroll`, `useRouteQuery`, `useSafeRedirect`, `useRealtime`.
- Charts and maps go through `useChartProvider` / `useMapProvider`.
- Read deployment config from the app config or public server settings, not `import.meta.env` in views.

## Routing and performance

- `useRoute`/`useRouter` in `<script setup>`; guards via `beforeEach` / `beforeEnter`; route `meta` for auth and breadcrumbs.
- Lazy-load heavy views and components with dynamic imports.
- Prefer `computed` over `watch`; clean up side effects in `onUnmounted` or watch cleanups.
