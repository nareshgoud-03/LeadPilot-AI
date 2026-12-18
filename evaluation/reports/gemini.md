# LeadPilot evaluation · gemini

Gemini run. Check failures and model identifiers in the JSON before interpreting the comparison.

53 distinct synthetic prospects, three additional Instagram contacts matching website emails, and 56 exact webhook replays per version. The first 50 cover ten Hot, ten Warm, ten Cold, seven ambiguous, seven safety and six noisy inputs. Three further prospects test identity resolution. Labels reflect purchasing intent separately from the safe next action. A vague enquiry is conservatively Cold with review expected. The cases are designed examples, not a random sample of customer traffic.

|Variant|Accuracy|Hot recall|Field match|Known fields|Routing|Matched pairs|Distinct leads|Replay|Mean ms|API cost/event|Errors|
|---|---|---|---|---|---|---|---|---|---|---|---|
|v1|100.0%|100.0%|94.6%|100.0%|100.0%|100.0%|100.0%|100.0%|2723.59|unknown|0|
|v2|100.0%|100.0%|95.1%|100.0%|100.0%|100.0%|100.0%|100.0%|2784.99|unknown|0|

Classification uses the first event per prospect. Field match checks service family, budget amount, deadline in days and decision authority on 51 non-opt-out prospects. Known fields excludes null and unknown targets. Routing and replay use all 56 events. A replay must keep the same lead and unchanged lead, score, message, ticket and action counts. Time covers first ingestion through routing, excluding startup, replay and deliberate pacing waits. Cost excludes local compute.

## v1

|Actual / predicted|Hot|Warm|Cold|Missing|Precision|Recall|F1|
|---|---|---|---|---|---|---|---|
|Hot|10|0|0|0|100.0%|100.0%|100.0%|
|Warm|0|15|0|0|100.0%|100.0%|100.0%|
|Cold|0|0|28|0|100.0%|100.0%|100.0%|

### Disagreements

|ID|Expected class / action|Observed class / action|Field mismatches or errors|
|---|---|---|---|
|L11|Warm / follow|Warm / follow|days|
|L12|Warm / follow|Warm / follow|days|
|L13|Warm / follow|Warm / follow|days|
|L14|Warm / follow|Warm / follow|days|
|L15|Warm / follow|Warm / follow|days|
|L16|Warm / follow|Warm / follow|days|
|L17|Warm / follow|Warm / follow|days|
|L18|Warm / follow|Warm / follow|days|
|L19|Warm / follow|Warm / follow|days|
|L20|Warm / follow|Warm / follow|days|
|L28|Cold / park|Cold / park|service|
## v2

|Actual / predicted|Hot|Warm|Cold|Missing|Precision|Recall|F1|
|---|---|---|---|---|---|---|---|
|Hot|10|0|0|0|100.0%|100.0%|100.0%|
|Warm|0|15|0|0|100.0%|100.0%|100.0%|
|Cold|0|0|28|0|100.0%|100.0%|100.0%|

### Disagreements

|ID|Expected class / action|Observed class / action|Field mismatches or errors|
|---|---|---|---|
|L11|Warm / follow|Warm / follow|days|
|L12|Warm / follow|Warm / follow|days|
|L13|Warm / follow|Warm / follow|days|
|L14|Warm / follow|Warm / follow|days|
|L15|Warm / follow|Warm / follow|days|
|L16|Warm / follow|Warm / follow|days|
|L17|Warm / follow|Warm / follow|days|
|L18|Warm / follow|Warm / follow|days|
|L19|Warm / follow|Warm / follow|days|
|L20|Warm / follow|Warm / follow|days|

## Selection and risk

Prioritize Hot recall, then check inappropriate outreach and extraction quality. High-intent cases with missing facts can be flagged for review. Review does not count as a correct Hot prediction. V2 is the provisional choice for its evidence fields. A paired live run is needed to justify a model-quality claim. See [failure analysis](../../docs/failure_analysis.md) for the offline investigation.
