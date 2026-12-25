# Postmortem: Incident 2026-014

Classification: restricted to engineering and support.

## Summary

On 19 May 2026, customers could not see new sensor readings for 94 minutes. The incident was classified as SEV1. About 310 customers were affected. No readings were lost, because the sensors stored them and sent them later.

## Timeline

- 14:02: Version 8.12 of the ingestion service was deployed.
- 14:11: Error rates rose. The primary was paged and acknowledged after three minutes.
- 14:20: The incident was raised from SEV2 to SEV1.
- 14:35: The team suspected the message queue and restarted it. This did not help.
- 15:28: The deployment was rolled back.
- 15:45: All readings had been processed, and the incident was closed.

## Causes

Version 8.12 contained a database migration that locked the readings table. The migration had been tested with only 2,000 rows, while production has about 900 million.

The rollback came late. The on-call handbook says that a deployment within the last two hours should be rolled back first, but the team investigated the queue instead. They hesitated because the deployment contained a migration and the database owner was not present.

## Actions

| Action | Owner | Due |
|---|---|---|
| Test migrations against a copy of production data | Platform team | 12 June 2026 |
| Add a deployment marker to all dashboards | Platform team | 29 May 2026 |
| Name a deputy for the database owner | Head of engineering | 5 June 2026 |
