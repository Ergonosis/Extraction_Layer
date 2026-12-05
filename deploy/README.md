# Deploy tooling

- `migrate-portal-database.sh`: run `flask db upgrade` using the API image digest.
- `build-portal-local.sh` / `.ps1`: explicitly build the Firebase static bundle
  with bun. These are not invoked by backend image builds.

The backend workflow owns schema-before-Service deployment. Frontend releases
are separate; neither local builds nor cloud deployment run merely by editing files.
