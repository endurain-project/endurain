# Strava API reference

Strava linking, sync and bulk export import. See [Integrations](../features/integrations.md) and [Importing data](../features/importing.md).

## Routes

::: backend.app.modules.integrations.strava.router
    handler: python
    options:
      docstring_style: google

## Account linking

::: backend.app.modules.integrations.strava.service
    handler: python
    options:
      docstring_style: google

## Activity sync

::: backend.app.modules.integrations.strava.activity_service
    handler: python
    options:
      docstring_style: google

## Gear sync

::: backend.app.modules.integrations.strava.gear_service
    handler: python
    options:
      docstring_style: google

## Bulk import

::: backend.app.modules.integrations.strava.bulk_import_service
    handler: python
    options:
      docstring_style: google

## Client and token handling

::: backend.app.modules.integrations.strava.client_service
    handler: python
    options:
      docstring_style: google

## Rate limits

::: backend.app.modules.integrations.strava.rate_limit_store
    handler: python
    options:
      docstring_style: google

## Schemas

::: backend.app.modules.integrations.strava.schema
    handler: python
    options:
      docstring_style: google
