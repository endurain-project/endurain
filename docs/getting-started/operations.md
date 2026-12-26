# Updates and backups

## Updating

1. Back up your files and database (see below).
2. Read the [release notes](https://github.com/endurain-project/endurain/releases) for breaking changes.
3. In `docker-compose.yml`, update the image tag. If you use the `:latest` tag, no change is needed.
4. Pull the new image and restart:

```bash
cd /var/opt/endurain
sudo docker compose pull
sudo docker compose up -d
```

The API migrates the database when it starts. To run the migrations as a step of their own before a rollout, see [Deploying with a migration step](scaling-and-background-jobs.md#deploying-with-a-migration-step):

```bash
sudo docker compose pull
sudo docker compose run --rm endurain-migrate
sudo docker compose up -d
```

When the step fails, its exit status is not `0` and the log says why. Do not start the new version then: fix the cause and run the step again.

Postgres has release notes of its own: check the [Postgres release notes](https://www.postgresql.org/docs/release/) for breaking changes. Minor upgrades (for example 18.1 to 18.2) are generally safe. Major upgrades are often breaking and need a dump and restore.

## Check the configuration first

`check-config` loads the settings and runs the validations Endurain makes at startup, without starting it, so a deploy pipeline can stop a bad configuration before a rollout. Run it with the image and the environment of the deployment:

```bash
sudo docker run --rm --env-file .env --entrypoint python \
  ghcr.io/endurain-project/endurain:latest -m cli check-config
```

`--entrypoint python` is required: the image's own entrypoint ignores the command and starts the server. To use the environment, networks and secrets of the compose file instead, run `sudo docker compose run --rm --no-deps --entrypoint python endurain -m cli check-config`. Pass `-e APP_ROLE=worker`, `scheduler` or `migrate` to check the environment of [another role](scaling-and-background-jobs.md#container-roles).

It checks:

- the deployment shape (see [Startup validation](scaling-and-background-jobs.md#startup-validation));
- the required variables and secrets, and variables that are no longer read;
- the state, event, storage, lock and audit copy addresses;
- the job queue settings;
- that the settings fit the container's role (`APP_ROLE`, `BEHIND_PROXY`).

The command exits with `0` when the configuration is valid. Otherwise it exits with `1` and prints every problem it found, in the words startup uses. Invalid settings are reported first: fix those and run it again to see the rest. It does not check the data and log directories, because a pipeline does not mount them.

By default it connects to nothing. Add `--connect` to also check that PostgreSQL, Redis and the S3 storage answer:

- it runs from where the deployment runs, since it needs the same network;
- the S3 check writes an empty object under the configured prefix and deletes it, so it also proves the credentials can write;
- Redis and S3 also need the [`endurain-distributed` image](scaling-and-background-jobs.md#choosing-a-deployment-shape), and this is where the wrong image shows;
- a bucket used only for audit copies (`AUDIT_EXTERNAL_SINK_URI`) is not contacted.

## Backups

Back up these directories:

```bash
/var/opt/endurain/backend/data
/var/opt/endurain/backend/logs
```

Also back up the Postgres database with a database dump. Copying the `/var/opt/endurain/postgres` volume is not reliable: it can be corrupted if the database is writing when the copy runs.

In the data folder, the originals of your activities, photos and profile images cannot be rebuilt, while thumbnails can. Keep your `FERNET_KEY` (every key, if you rotate it) and `SECRET_KEY` with the backup. See [Storage and backups](storage-and-backups.md) for what each folder holds, what to keep, how to restore and which secrets matter, and [Monitoring](monitoring.md) for health checks and logs.
