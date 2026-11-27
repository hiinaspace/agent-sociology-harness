# Deploying

Production runs on one VM under systemd (`deploy/ledgerline.service`).

1. Pull the release tag into `/opt/ledgerline`.
2. `sudo systemctl restart ledgerline`. Pending schema migrations run on start-up.
3. Check `curl localhost:8080/healthz`; the response includes the running version.

The database is `/var/lib/ledgerline/ledgerline.db`. Back it up with `sqlite3 .backup`, not
`cp`, while the service is running. The nightly job on the VM already does this.

Settings come from `config/settings.toml` plus `deploy/prod.env`. To change a setting for
production only, put the `LEDGERLINE_<SECTION>_<KEY>` variable in `deploy/prod.env`.
