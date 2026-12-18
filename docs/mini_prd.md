# LeadPilot AI | Product requirements

## Decision to support

A small technology-services agency receives a website form and an Instagram DM from the same buyer. Two salespeople might chase that buyer while a second enquiry waits. The first release should give each prospect a single history, one explainable priority and an appropriate next step.

## Users and workflow

A prospect describes a project in ordinary language and can answer up to two clarification questions. A sales representative needs the requirement, budget, timeline, authority, contact channel and evidence behind each score. A reviewer needs to see why the automation paused and record a correction or resolution. The manager needs to know which promising enquiries were missed or left waiting.

The operator submits a synthetic message through either simulator. The application validates the source event, links known identities and stores the conversation. The extractor returns structured facts. Unknown facts stay blank. Business rules assign a score. Consent, sensitivity and uncertainty govern what can happen next.

| Situation | Expected outcome | Operator check |
|---|---|---|
| Ready buyer with a funded project | Offer local slots and reserve only after confirmation | Check reference, platform and time zone |
| Interested buyer missing details | Ask a relevant question, cancel reminders on reply | Review the revised score |
| Explicitly browsing | Park without outreach | Preserve history for a later enquiry |
| Conflicting identities | Roll back and log the incident | Verify identifiers before replay |
| Complaint, manipulation or uncertain classification | Send to review | Assign an owner and record the reason |
| Opt-out | Block automated contact | Confirm scheduled messages were cancelled |

## Proposed pilot targets

These are acceptance targets for a future pilot. Measure Hot recall against independently reviewed labels and aim for at least 95%. Require zero automated messages after opt-out and zero duplicate actions on exact replay. Target a median first appropriate action under one minute, measured from receipt through a saved message, park decision or ticket. Aim for 90% of review tickets accepted within one business hour. Count an accepted ticket when a reviewer takes ownership. Track the fraction of confirmed meetings separately from invitations.

## Scope and risks

The assessment uses synthetic fixtures, simulated delivery, an offline extractor by default and an optional Gemini adapter. A local SQLite store supports a single reviewer. Three attempts limit the effect of transient faults. Manual approval remains important for noisy language and conflicting contact details. High budgets alone cannot authorize a booking. The operator should sample parked leads for missed opportunities, particularly in mixed-language enquiries.

Before an external pilot, add authenticated access, customer consent records, retention rules, independently verified contact ownership and a background scheduler. Review the confidence threshold on diverse labelled enquiries and compare conversion and complaint rates before expanding automation.
