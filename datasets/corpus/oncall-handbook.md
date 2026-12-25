# On-call Handbook

This handbook explains how Ferrowick operates its cloud platform outside office hours. It is owned by the platform team.

## Rotation

Each on-call shift lasts seven days and starts on Tuesday at 10:00. Two people are on call at any time: a primary and a secondary. The secondary takes over if the primary does not respond.

Engineers join the rotation after three months at the company and after shadowing two complete shifts. Nobody is scheduled for more than one shift in any four-week period.

On-call engineers receive 350 euros per shift, plus 45 euros for each hour worked between 22:00 and 07:00. After being woken at night, an engineer may start the next working day up to four hours later.

## Severity levels

| Level | Meaning | Acknowledge within | Update stakeholders every |
|---|---|---|---|
| SEV1 | Customers cannot read sensor data, or data is being lost | 5 minutes | 30 minutes |
| SEV2 | A major feature is broken, but a workaround exists | 15 minutes | 2 hours |
| SEV3 | Minor problem with little customer impact | 1 working day | Not required |

When in doubt, choose the higher severity. It can be lowered later.

## Escalation

If the primary does not acknowledge a page in time, the secondary is paged automatically. If neither responds within 20 minutes of the first page, the engineering manager on duty is called by phone.

A SEV1 always needs an incident commander. The primary holds this role until someone else explicitly takes over. The incident commander coordinates and does not debug.

The head of engineering must be informed of every SEV1 within one hour, at any time of day.

## Communication

All incident work happens in a dedicated chat channel named after the incident number. The support team writes customer updates. Engineers should not contact customers directly during an incident.

## Rolling back

If an incident began within two hours of a deployment, roll that deployment back first and investigate afterwards. Rollbacks do not need approval. Database migrations are the exception: they must never be rolled back without the database owner present.

## Postmortems

Every SEV1 and SEV2 needs a written postmortem within five working days. It describes the timeline, the impact, the contributing causes and the follow-up actions. Postmortems are blameless: they describe decisions and systems, not personal failings.

Each follow-up action needs an owner and a due date. The platform team reviews open actions on the first Monday of each month.
