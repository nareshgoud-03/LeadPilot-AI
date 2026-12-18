"""Run both prompt configurations against the same fixed, synthetic events."""
import sys
from pathlib import Path
base = Path.cwd()
if not (base / 'evaluation' / 'cases.json').is_file():
    raise SystemExit("Open CMD inside the extracted LeadPilot_AI directory first.")
sys.path.insert(0, str(base))
import argparse
import json
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from statistics import mean
from hashlib import sha256
from app.config import settings

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.db.database import Base
from app.db.models import Lead, LeadScore, OutboundMessage, HumanReviewTicket, ActionExecutionHistory
from app.llm.qualification_agent import QualificationAgent, get_llm_provider
from app.schemas.lead import InstagramLeadIn, WebsiteLeadIn
from app.services.booking_service import ensure_default_availability
from app.services.normalization import normalize_website_payload, normalize_instagram_payload
from app.services.pipeline import ingest_normalized_event

ROOT = base / 'evaluation'
from app.llm.gemini_provider import GeminiProvider
from app.llm.base import LLMProviderError


class PacedGemini(GeminiProvider):
    last = None
    calls = 0
    pause = 0.
    errors = 0
    def generate_json(self, *args, **kwargs):
        cls = type(self)
        if cls.last is not None:
            delay = max(0, 5.2 - (time.monotonic() - cls.last))
            time.sleep(delay)
            cls.pause += delay
        cls.last = time.monotonic()
        cls.calls += 1
        try:
            result = super().generate_json(*args, **kwargs)
            cls.errors = 0
            return result
        except LLMProviderError as err:
            cls.errors += 1
            if 'HTTP 429' in str(err):
                print('Rate limit reached. Waiting 65 seconds.',flush=True)
                time.sleep(65)
                cls.pause += 65
            if cls.errors >= 3 or any('HTTP '+str(n) in str(err) for n in (400,401,403,404)):
                raise SystemExit('Stopped after provider error: '+str(err))
            raise

LABELS = ['Hot', 'Warm', 'Cold']
ROUTES = dict(INITIATE_CONSULTATION_BOOKING='book', SEND_WARM_FOLLOWUP='follow',
              PARK_COLD_LEAD='park', CREATE_HUMAN_REVIEW_TICKET='review',
              SECURITY_HUMAN_REVIEW='security', ESCALATE_SENSITIVE_HUMAN_REVIEW='sensitive',
              STOP_ALL_COMMUNICATION='stop', AWAITING_CLARIFICATION='clarify')


def extract(q):
    service = (q.get('service_requirement') or '').lower()
    family = next((name for term, name in [('commerce','shop'), ('store','shop'),('shopify','shop'),
        ('web','web'),('landing','web'),('app','app'),('crm','crm'),('chatbot','crm'),
        ('seo','seo'),('cloud','cloud')] if term in service), service or None)
    t = q.get('timeline') or ''
    match = re.search(r'(\d+)\s*days?', t, re.I)
    return dict(service=family, budget=q.get('budget_amount'), days=int(match[1]) if match else t or None,
                authority=q.get('decision_maker_status','unknown'))


def counts(db):
    return [db.query(model).count() for model in
            (Lead, LeadScore, OutboundMessage, HumanReviewTicket, ActionExecutionHistory)]


def execute(cases, provider, version, database):
    engine = create_engine('sqlite:///'+database.as_posix())
    Base.metadata.create_all(engine)
    agent = QualificationAgent(PacedGemini() if provider=='gemini' else get_llm_provider(provider),version)
    results, ids = [], {}
    with Session(engine, autoflush=False) as db:
        ensure_default_availability(db)
        for c in cases:
            print(f"{version.upper()} | {c['id']} of {len(cases)} | Gemini attempts so far: {PacedGemini.calls}",flush=True)
            PacedGemini.pause = 0.
            payload = c['payload']
            event = (normalize_website_payload(WebsiteLeadIn(**payload)) if c['source']=='website'
                     else normalize_instagram_payload(InstagramLeadIn(**payload)))
            usage = getattr(agent.provider, "usage", [])
            offset = len(usage)
            start = time.perf_counter()
            row = dict(id=c['id'], expected=c['expected'], label=None, route=None,
                       fields={}, replay=False, identity=False, error=None)
            try:
                r = ingest_normalized_event(db,event,agent)
                row['ms'] = round((time.perf_counter()-start-PacedGemini.pause)*1000,2)
                if r.get('error_queued'):
                    row['error'] = r.get('error_type','queued')
                lead_id = r['lead_id']
                row['identity'] = (ids[c['match']]==lead_id if 'match' in c else lead_id not in ids.values())
                ids[c['id']] = lead_id
                route = r.get('routing') or {}
                score = r.get('scoring') or {}
                row.update(label=score.get('classification'), score=score.get('score'), confidence=score.get('confidence'),
                           fields=extract(r.get('qualification') or {}),
                           route=ROUTES.get(route.get('action_type'),route.get('action_type')),
                           reason=score.get('reason'), model=score.get('model_name'),
                           outbound=db.query(OutboundMessage).filter_by(lead_id=lead_id).count())
                before=counts(db)
                replay=ingest_normalized_event(db,event,agent)
                row['replay']=replay['idempotent_replay'] and counts(db)==before and replay['lead_id']==lead_id
            except Exception as exc:
                db.rollback()
                row['error']=type(exc).__name__
                row.setdefault('ms',round((time.perf_counter()-start-PacedGemini.pause)*1000,2))
            row["api_cost_usd"] = 0 if provider == "mock" else None
            if provider == "gemini" and not row["error"]:
                observed = usage[offset:]
                if not observed and row["route"] == "stop":
                    row["api_cost_usd"] = 0
                elif observed and all(a is not None and b is not None for a,b in observed):
                    row["input_tokens"] = sum(a for a,b in observed)
                    row["output_tokens"] = sum(b-a for a,b in observed)
                    if settings.input_usd_per_million is not None and settings.output_usd_per_million is not None:
                        row["api_cost_usd"] = (row["input_tokens"] * settings.input_usd_per_million +
                                               row["output_tokens"] * settings.output_usd_per_million) / 1e6
            results.append(row)
    engine.dispose()
    return results


def ratio(a,b):
    return round(a/b,4) if b else 0


def summarize(rows):
    primary=[r for r in rows if 'match' not in r]
    matrix=[[sum(r['expected']['label']==x and r['label']==y for r in primary)
             for y in LABELS+[None]] for x in LABELS]
    metrics={}
    for i,key in enumerate(LABELS):
        tp=matrix[i][i]
        p=ratio(tp,sum(row[i] for row in matrix))
        recall=ratio(tp,sum(matrix[i]))
        metrics[key]=dict(precision=p,recall=recall,f1=ratio(2*p*recall,p+recall))
    checks=[(r['expected']['fields'][k],r['fields'].get(k,'absent')) for r in primary
            if r['expected']['route']!='stop' for k in r['expected']['fields']]
    return dict(matrix=matrix, classes=metrics,
        accuracy=mean(r['expected']['label']==r['label'] for r in primary),
        extraction=mean(a==b for a,b in checks),
        known=mean(a==b for a,b in checks if a not in [None,'unknown']),
        routing=mean(r['route']==r['expected']['route'] for r in rows),
        matching=mean(r['identity'] for r in rows if 'match' in r),
        unique=mean(r['identity'] for r in primary),
        replay=mean(r['replay'] for r in rows),
        cost=(f"{mean(r['api_cost_usd'] for r in rows):.8f} USD" if all(
            r["api_cost_usd"] is not None for r in rows) else "unknown"),
        latency=round(mean(r['ms'] for r in rows),2),
        failed=sum(bool(r['error']) for r in rows))


def report(data):
    mode=data['provider']
    lines=['# LeadPilot evaluation · '+mode, '',
      ('**Offline run.** V1 and V2 select different evidence formats in the same deterministic extractor. '
       'These measurements test the workflow. They cannot establish how a language model responds to either prompt.'
       if mode=='mock' else 'Gemini run. Check failures and model identifiers in the JSON before interpreting the comparison.'),
      '', '53 distinct synthetic prospects, three additional Instagram contacts matching website emails, and 56 exact webhook replays per version. '
      'The first 50 cover ten Hot, ten Warm, ten Cold, seven ambiguous, seven safety and six noisy inputs. Three further prospects test identity resolution. '
      'Labels reflect purchasing intent separately from the safe next action. A vague enquiry is conservatively Cold with review expected. '
      'The cases are designed examples, not a random sample of customer traffic.', '',
      '|Variant|Accuracy|Hot recall|Field match|Known fields|Routing|Matched pairs|Distinct leads|Replay|Mean ms|API cost/event|Errors|',
      '|---|---|---|---|---|---|---|---|---|---|---|---|']
    for v,run in data['runs'].items():
        m=run['summary']
        nums=[m['accuracy'],m['classes']['Hot']['recall']]+[m[k] for k in ['extraction','known','routing','matching','unique','replay']]
        lines.append('|'+v+'|'+''.join(f'{x:.1%}|' for x in nums)+f"{m['latency']}|{m['cost']}|{m['failed']}|")
    lines+=['','Classification uses the first event per prospect. Field match checks service family, budget amount, deadline in days and decision authority on 51 non-opt-out prospects. Known fields excludes null and unknown targets. Routing and replay use all 56 events. A replay must keep the same lead and unchanged lead, score, message, ticket and action counts. Time covers first ingestion through routing, excluding startup, replay and deliberate pacing waits. Cost excludes local compute.','']
    for v,run in data['runs'].items():
        m=run['summary']
        lines+=['## '+v,'','|Actual / predicted|Hot|Warm|Cold|Missing|Precision|Recall|F1|','|---|---|---|---|---|---|---|---|']
        for i,k in enumerate(LABELS):
            lines.append('|'+k+'|'+'|'.join(map(str,m['matrix'][i]))+'|'+''.join(f'{n:.1%}|' for n in m['classes'][k].values()))
        lines+=['','### Disagreements','','|ID|Expected class / action|Observed class / action|Field mismatches or errors|','|---|---|---|---|']
        for r in run['rows']:
            e=r['expected']
            diff=[k for k,vv in e['fields'].items() if r['fields'].get(k)!=vv]
            if r['error'] or diff or e['label']!=r['label'] or e['route']!=r['route'] or not r['replay'] or not r['identity']:
                lines.append(f"|{r['id']}|{e['label']} / {e['route']}|{r['label']} / {r['route']}|{r['error'] or ', '.join(diff) or 'See decision trace'}|")
    lines+=['','## Selection and risk','',
      'Prioritize Hot recall, then check inappropriate outreach and extraction quality. High-intent cases with missing facts can be flagged for review. Review does not count as a correct Hot prediction. '
      'V2 is the provisional choice for its evidence fields. See Live_Comparison.md for the separate paired live benchmark. '
      'See [failure analysis](../../docs/failure_analysis.md) for the offline investigation.']
    return '\n'.join(lines)+'\n'


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--provider',choices=['mock','gemini'],default='gemini')
    mode=parser.parse_args().provider
    if mode=='gemini':
        if not settings.gemini_api_key:
            raise SystemExit('Missing API key in local .env')
        print("Live evaluation with",settings.gemini_model,flush=True)
    raw=(ROOT/'cases.json').read_bytes()
    cases=json.loads(raw)
    data=dict(provider=mode,sha256=sha256(raw).hexdigest(),runs={})
    out=ROOT/'reports'
    out.mkdir(exist_ok=True)
    with TemporaryDirectory() as directory:
        for version in ('v1','v2'):
            rows=execute(cases,mode,version,Path(directory)/(version+'.db'))
            for row,case in zip(rows,cases):
                if 'match' in case:
                    row['match']=case['match']
            data['runs'][version]=dict(summary=summarize(rows),rows=rows)
            print(version,data['runs'][version]['summary'],flush=True)
            (out/(mode+'.partial.json')).write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf8')
    (out/(mode+'.partial.json')).unlink(missing_ok=True)
    (out/(mode+'.json')).write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf8')
    (out/(mode+'.md')).write_text(report(data),encoding='utf8')
    if any(run['summary']['failed'] for run in data['runs'].values()):
        raise SystemExit('Incomplete run. Check errors before using these results.')
    print('Finished. Reports saved to',out,flush=True)
