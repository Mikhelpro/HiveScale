# Operations

Nothing is deployed. Creating Render services, changing EMQX rules or migrating real data needs the owner's approval each time.

## Secrets

Keep them in the host's secret store. None belongs in the repository or in chat.

| Secret | Used by | Where it lives | Replace it by |
|---|---|---|---|
| `HIVESCALE_DATABASE_URL` | API, worker, migrations | Host secret store | New database password, restart both |
| `HIVESCALE_MQTT_PASSWORD` | Worker | Host secret store, hash in `mqtt_credentials` | New value, `hivescale service-credential`, restart worker |
| `HIVESCALE_OIDC_CLIENT_SECRET` | API, only with OIDC | Host secret store | At the provider, restart API |
| People's passwords | Sign-in | Argon2 hash in `users` | The person under Password, or an owner under People |
| EMQX database login | EMQX | EMQX secret store | Use a login that can only read `mqtt_credentials` |
| Broker private key | EMQX | EMQX | Renew. Boards trust the CA, so keep the CA |
| Board MQTT password | One board | Board flash, hash in the database, EMQX Serverless user list | `provision-device ID --replace`, then 2.5 of the guide |
| Board setup code | One board | Protected label, board flash, derived key in the database | Same |
| `.env`, `.local` | Development only | This computer | Delete both, run `dev.py setup` |

## First deployment

The owner's steps with EMQX Serverless are in [DEPLOYMENT.md](DEPLOYMENT.md). With a self-hosted or dedicated EMQX:

1. The owner decides the open points in `DECISIONS.md`.
2. EMQX: load `infra/emqx/acl.conf`, point its PostgreSQL authentication at `mqtt_credentials`, set the default to deny. Test with
   a throwaway board id that other boards' topics are refused before connecting a real one.
3. Apply `infra/render.yaml`, fill in the secrets it asks for. Migrations run before each release.
4. `hivescale service-credential`, then `hivescale create-org --name … --owner-email … --owner-name …`.
5. `/readyz` must show database, worker and mqtt as true. Monitor all three: the endpoint answers 200 when only the worker is down.
6. Provision one board and run the bench checklist against staging.

## Backup

Use the host's automatic backups, plus a daily copy kept elsewhere:

```powershell
pg_dump -Fc --no-owner -f hivescale.dump $env:HIVESCALE_DATABASE_URL
```

Restore into a new, empty database, compare row counts, then switch `HIVESCALE_DATABASE_URL`:

```powershell
pg_restore --exit-on-error --no-owner -d $env:NEW_DATABASE_URL hivescale.dump
```

`python tools/dev.py drill` does this with the demo data. Repeat it with a production copy every quarter. Boards keep 5.5 days
of readings, but only those not yet confirmed. Readings confirmed after the last backup are lost with the database.

## Rollback

1. Application: redeploy the previous image. Database changes must stay compatible with the version before them.
2. A migration that went wrong: stop API and worker, restore the backup taken just before. Do not use `alembic downgrade` on real data.
   Boards keep measuring and deliver afterwards.
3. Firmware: upload the baseline. Calibration is kept.
