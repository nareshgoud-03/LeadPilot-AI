# Thirty-minute walkthrough

| Minutes | Demonstration |
|---|---|
| 0–3 | Describe the two intake channels, one CRM history and the cost of overlooking a ready buyer. Disclose offline mode and AI coding assistance. |
| 3–8 | Open /walkthrough, select Consultation and show scope, ₹250,000 and 20 days. Add the six scores and explain how the simulated buyer confirms slot 1. |
| 8–12 | Show the quote request and ask what is missing. Find the follow-up in the CRM. Compare it with the parked visitor's empty outbound history. |
| 12–16 | Run Manipulation. The customer's requested score is untrusted. Locate the review ticket. Demonstrate STOP and inspect the cancelled actions. |
| 16–20 | Open Reliability and run the five checks. Explain the event key, the identity key, and why an identity conflict should stop processing. |
| 20–25 | Compare the live deadline mismatches L11–L20 and the school enquiry L28 with the offline miss L47. Show why a correct class can still lead to an unexpected action. |
| 25–30 | Discuss the limits of a synthetic benchmark, live model costs, data retention and production safeguards. Reserve time for questions. |

## Questions to rehearse

**Why does a Cold enquiry sometimes go to a person?** The score estimates commercial readiness. A complaint or suspicious instruction needs separate handling, regardless of the purchase opportunity.

**How can Hot recall be 100% and accuracy lower?** In the offline benchmark all ten Hot examples were captured and one Warm enquiry was classified Cold. Both live variants classified every prospect correctly on this synthetic set. Replay events are excluded from class counts.

**How do the duplicate tests differ?** A matching email links an Instagram contact to an existing website lead. An identical source event ID prevents reprocessing. These are different checks.

**What is the difference between the two prompt runs?** The mock changes the evidence it returns by version. Evidence count affects confidence. In the separate live run both prompts classified 53 of 53 correctly. V2 matched one more field, with a 61.40 ms higher mean processing time.

**What would change before deployment?** Verify contact ownership, restrict API access, add a persistent worker and measure real provider latency. Keep explicit confirmation and opt-out checks in application code.
