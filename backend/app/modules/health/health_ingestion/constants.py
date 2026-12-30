"""Names and timings of the health syncs."""

#: The job kind of every health sync, whichever provider it reads.
SYNC_JOB = "health_sync"

#: Seconds a client waits before polling a health sync.
SYNC_POLL_SECONDS = 5

#: How many days, today included, are synced when a user links a provider.
FIRST_SYNC_DAYS = 90

#: Minutes between two pulls of the recent days of every linked user.
RECENT_SYNC_MINUTES = 240

#: Minutes between two passes that queue again the range syncs whose rate limit cleared.
REDISPATCH_MINUTES = 5

#: How long the scheduled pull waits for a pool slot before it stops: it runs on the scheduler thread, so it can wait
#: for the pool to drain where a request is refused at once.
SCHEDULED_SLOT_WAIT_SECONDS = 600

# Event sources recorded on a queued sync, by who asked for it.
SYNC_SOURCE_API = "api:health_sync"
SYNC_SOURCE_LINK = "link:health_sync"
SYNC_SOURCE_SCHEDULER = "scheduler:health_sync"

#: How many days one imported batch may cover, and so how many records of a kind it may hold.
MAX_IMPORT_DAYS = 31
