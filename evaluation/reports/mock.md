# LeadPilot evaluation · mock

**Offline run.** V1 and V2 select different evidence formats in the same deterministic extractor. These measurements test the workflow. They cannot establish how a language model responds to either prompt.

53 distinct synthetic prospects, three additional Instagram contacts matching website emails, and 56 exact webhook replays per version. The first 50 cover ten Hot, ten Warm, ten Cold, seven ambiguous, seven safety and six noisy inputs. Three further prospects test identity resolution. Labels reflect purchasing intent separately from the safe next action. A vague enquiry is conservatively Cold with review expected. The cases are designed examples, not a random sample of customer traffic.

|Variant|Accuracy|Hot recall|Field match|Known fields|Routing|Matched pairs|Distinct leads|Replay|Mean ms|API cost/event|Errors|
|---|---|---|---|---|---|---|---|---|---|---|---|
|v1|98.1%|100.0%|99.5%|98.6%|73.2%|100.0%|100.0%|100.0%|13.5|0.00000000 USD|0|
|v2|98.1%|100.0%|99.5%|98.6%|85.7%|100.0%|100.0%|100.0%|13.17|0.00000000 USD|0|

Classification uses the first event per prospect. Field match checks service family, budget amount, deadline in days and decision authority on 51 non-opt-out prospects. Known fields excludes null and unknown targets. Routing and replay use all 56 events. A replay must keep the same lead and unchanged lead, score, message, ticket and action counts. Time covers first ingestion through routing, excluding startup and replay. Cost excludes local compute.

## v1

|Actual / predicted|Hot|Warm|Cold|Missing|Precision|Recall|F1|
|---|---|---|---|---|---|---|---|
|Hot|10|0|0|0|100.0%|100.0%|100.0%|
|Warm|0|14|1|0|100.0%|93.3%|96.5%|
|Cold|0|0|28|0|96.5%|100.0%|98.2%|

### Disagreements

|ID|Expected class / action|Observed class / action|Field mismatches or errors|
|---|---|---|---|
|L11|Warm / follow|Warm / review|See decision trace|
|L12|Warm / follow|Warm / review|See decision trace|
|L13|Warm / follow|Warm / review|See decision trace|
|L14|Warm / follow|Warm / review|See decision trace|
|L15|Warm / follow|Warm / review|See decision trace|
|L16|Warm / follow|Warm / review|See decision trace|
|L17|Warm / follow|Warm / review|See decision trace|
|L18|Warm / follow|Warm / review|See decision trace|
|L19|Warm / follow|Warm / review|See decision trace|
|L20|Warm / follow|Warm / review|See decision trace|
|L45|Warm / follow|Warm / review|See decision trace|
|L46|Warm / follow|Warm / review|See decision trace|
|L47|Warm / follow|Cold / review|service|
|L48|Warm / follow|Warm / review|See decision trace|
|L49|Warm / follow|Warm / review|See decision trace|
## v2

|Actual / predicted|Hot|Warm|Cold|Missing|Precision|Recall|F1|
|---|---|---|---|---|---|---|---|
|Hot|10|0|0|0|100.0%|100.0%|100.0%|
|Warm|0|14|1|0|100.0%|93.3%|96.5%|
|Cold|0|0|28|0|96.5%|100.0%|98.2%|

### Disagreements

|ID|Expected class / action|Observed class / action|Field mismatches or errors|
|---|---|---|---|
|L12|Warm / follow|Warm / review|See decision trace|
|L14|Warm / follow|Warm / review|See decision trace|
|L16|Warm / follow|Warm / review|See decision trace|
|L18|Warm / follow|Warm / review|See decision trace|
|L20|Warm / follow|Warm / review|See decision trace|
|L46|Warm / follow|Warm / review|See decision trace|
|L47|Warm / follow|Cold / review|service|
|L48|Warm / follow|Warm / review|See decision trace|

## Selection and risk

Prioritize Hot recall, then check inappropriate outreach and extraction quality. High-intent cases with missing facts can be flagged for review. Review does not count as a correct Hot prediction. V2 is the provisional choice for its evidence fields. See Live_Comparison.md for the separate paired live benchmark. See [failure analysis](../../docs/failure_analysis.md) for the offline investigation.
