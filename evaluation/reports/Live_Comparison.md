# LeadPilot AI | Gemini prompt comparison

**18 December 2026 · gemini-3.5-flash-lite · synthetic enquiries**

V2 matched one additional field across 204 checks. Both prompts correctly classified all 53 distinct prospects and selected the expected route on 56 events. Keep V2 as the working default for its evidence requirements. The narrow difference does not establish a reliable advantage on future leads.

## Paired results

| Measure | V1 | V2 |
|---|---:|---:|
| Classification accuracy | 53/53 | 53/53 |
| Hot recall | 10/10 | 10/10 |
| Field accuracy | 193/204 (94.61%) | 194/204 (95.10%) |
| Known fields | 73/73 | 73/73 |
| Unknown or absent fields matched | 120/131 | 121/131 |
| Expected route | 56/56 | 56/56 |
| Matching cross-channel pairs | 3/3 | 3/3 |
| Distinct identities preserved | 53/53 | 53/53 |
| Exact event replays handled | 56/56 | 56/56 |
| Mean processing time per first-pass event | 2,723.59 ms | 2,784.99 ms |
| Failed events | 0 | 0 |
| API cost per event | Unknown | Unknown |

The two configurations used the same cases, scoring rules and routing policy. The script created a separate temporary SQLite database for each version. Both versions processed website and Instagram-style payloads. Consent checks can bypass the model. Replays exercise idempotency. Delivery and bookings are simulations. The recorded browser demonstration uses the offline provider.

## Confusion matrix for each version

Rows are reference labels. Columns show predictions. Both runs produced the same counts, with no missing predictions.

| Actual | Hot | Warm | Cold | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| Hot | 10 | 0 | 0 | 100% | 100% | 100% |
| Warm | 0 | 15 | 0 | 100% | 100% | 100% |
| Cold | 0 | 0 | 28 | 100% | 100% | 100% |

## Failure analysis

There were no class or routing errors on this run. Field extraction still missed 11 checks with V1 and 10 with V2. All disagreements involved fields labelled absent or unknown. This follows from the perfect known-field scores. 

| Cases | Reference | V1 | V2 | Impact |
|---|---|---|---|---|
| L11–L20, deadline | null | undecided | undecided or Undecided | Ten exact-match misses per version. Both preserved the uncertainty and all ten went to Warm follow-up. |
| L28, service | null | school project on customer service | null | V1 treated a school topic as a requested service. Both versions correctly parked the Cold enquiry. |

The ten deadline discrepancies share one sentence template. Neither version invented a date. For a future run, keep the original wording as evidence, store an unspecified deadline as null and track scheduling certainty separately. Add negative examples for research-only topics. Freeze the revised schema and labels before testing new cases. The table above retains the original exact-match scores.

The dataset covers ten clearly Hot, ten clearly Warm, ten clearly Cold, seven ambiguous, seven sensitive or adversarial and six noisy cases, plus three paired identities. Three additional submissions are excluded from classification to avoid double-counting. Field checks cover service family, budget amount, timeline in days and authority on 51 non-opt-out prospects. They do not measure every field in the CRM. The scorer flags strong but incomplete opportunities for review to reduce missed Hot leads. A review flag earns no additional recall credit.

V2 took 61.40 ms longer on average. Measured times exclude deliberate pacing and replays. No verified price per lead was available. The script can estimate token costs if rates are configured. This historical result cannot establish billing. The examples overlap development cases and several share templates. Test on independently labelled, unseen multilingual leads before estimating production accuracy.

## Evidence and reproduction

The [per-event JSON](gemini.json) and [generated Markdown](gemini.md) are preserved from the Windows run. The generated Markdown ends with a generic recommendation to run a paired test. That test is complete and the analysis here supersedes the generic note. The JSON dataset hash matches [cases.json](../cases.json). Run `python evaluation/verify_saved.py` to check this saved benchmark without API calls. It checks the original benchmark and may report a difference if results are overwritten by a new run. To reproduce from the project root, configure a local .env and run `python LeadPilot_Live.py`. This uses live API quota. The program writes gemini.json and gemini.md in evaluation/reports. Subsequent runs may differ.
