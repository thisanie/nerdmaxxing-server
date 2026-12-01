# Database Schema Updates

Run the schema command once against the target database before deploying application code that depends on a schema change:

```powershell
python -m scripts.migrate_schema
```

Set `DATABASE_URL` to the target database first. For production, run this from a controlled release environment with the production database credentials. Do not run schema changes from a Vercel function or app import. PostgreSQL runs are serialized with an advisory lock so overlapping migration commands do not execute the schema changes concurrently.

For the initial transition, the lock cannot coordinate with already-deployed app instances that still run schema changes during import. Use a maintenance window: stop or pause API and cron traffic, allow in-flight functions to finish, run the schema command, deploy the version without import-time DDL, then restore traffic.

The command applies the current SQLAlchemy model metadata and the additive compatibility updates in `ensure_local_schema`. That helper is the repository's existing schema reconciliation logic, not a complete historical migration ledger. Review and preserve its data updates when introducing a versioned migration framework.