# Health ingestion

How health data gets in from a provider, an app or an API key, and what a new health provider has to do.

Everything that is not specific to one provider lives in `backend/app/modules/health/health_ingestion/`. A provider signs in, fetches and maps. It never stores a record, and nothing in `health` or `training` names one: the import contract `health-provider-agnostic` in `backend/.importlinter` fails the build otherwise.

```mermaid
flowchart LR
    P["Provider module<br>fetch and map"] -- HealthBatch --> S["sync_service<br>schedule, range, resume, rate limit"]
    S --> B["service.store_batch"]
    A["App or API key<br>POST /health/import"] --> B
    G["Garmin export<br>fill = True"] --> B
    B --> R["The record of the day<br>of that data source"]
```

## The batch

`HealthBatch` (`contracts.py`) holds nights, daily steps, weigh-ins and daily water, at most one record of a kind per day. What each field means is in [What each value means](../integrate/health-and-streams.md#what-each-value-means), and every writer follows it.

- **A field left out keeps its stored value.** Leave out what the provider does not report. Do not send `None` for it: that clears the value.
- **The batch names no source.** `store_batch` takes the data source from its caller, so a provider cannot write as another.
- **Storing a batch twice changes nothing**, not even a `version`.
- **`fill=True`** writes only what a stored day lacks. The Garmin export import uses it.

## The syncs

`sync_service.py` runs every sync as one job kind, `health_sync`, with the provider in its payload.

| Sync | When | Days | On a rate limit |
| ---- | ---- | ---- | --------------- |
| Recent | At startup and every 4 hours, for every linked user | The provider's `recent_days` | Fails; the next one reads the same days |
| Range | When the user asks | What the user asked for | Waits, then continues where it stopped |
| First | After a successful link | The last 90 | Like a range |

A range is fetched one `window` at a time and each window is stored in a transaction of its own, so a pass can stop and resume between two. The recent sync has its own claim, so a long range never blocks it.

## Adding a health provider

A provider that also has activities starts with [Adding a provider](activity-ingestion.md#adding-a-provider), which covers the module, the link, the notifications and the frontend card. For its health data:

1. **Write `fetch_window(user_id, first_day, last_day)`.** It returns a `HealthBatch`, or `None` when the account is not linked or the provider rejected it. It opens its own client, holds no database session while it calls the provider, and raises `TooManyRequestsError(retry_at=...)` on a rate limit.
2. **Register it.** `<provider>/integration_service.register_health_provider()` calls `health_ingestion_integration.register_health_provider` with a `HealthProvider`:

    | Field | Meaning |
    | ----- | ------- |
    | `name` | The provider's `PROVIDER_NAME`: a lowercase letter, then lowercase letters, digits or `_`, at most 32 characters, and neither `manual` nor `client`. It becomes the `source` of its records |
    | `fetch_window` | The function above |
    | `linked_user_ids` | Pages through the users who linked the provider |
    | `window` | A `core.sync_range.WindowLimit`: the most days one call may cover, the strictest of the provider's calls and link methods |
    | `recent_days` | How many days, today included, the recent sync reads. Take more than one, because a watch can sync late |

    `module_registry.configure_application` calls it.
3. **Queue the first sync.** After a successful link, call `health_ingestion_integration.request_first_sync`.
4. **Offer a range.** A route of the provider calls `health_ingestion_integration.request_range_sync` and answers `202` with the job.
5. **Name it in `.importlinter`**, in every contract that lists the providers. `tests/architecture/test_provider_import_contracts.py` fails until you do.
6. **Optionally, give it a brand.** An entry in `frontend/src/constants/providerBrands.ts` sets its display name and logo. Without one it is shown by its `name`.

It needs no migration, no job kind, no scheduled job and no change in `health` or `training`. `backend/tests/health/health_ingestion/` runs a made-up provider through all of it.
