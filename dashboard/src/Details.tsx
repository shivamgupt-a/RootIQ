import { useState } from 'react'
import {
  AlertTriangle, ArrowRight, Bell, Box, ChevronDown, ChevronRight, CircleCheck,
  Clock3, FileSearch, ListOrdered, Search, Stethoscope, Target,
} from 'lucide-react'
import { number, time } from './replay'
import type { Alert, Diagnosis, Report } from './replay'

interface Selection {
  alerts: Alert[]
  choose: (id: string) => void
}

export function AlertList({alerts, selected, reports, choose}: Selection & {
  selected?: Alert; reports: Map<string,Report>
}) {
  return <section className="panel history">
    <div className="panel-heading"><h2><Bell/>Alert history <span className="count">{alerts.length}</span></h2></div>
    <div className="history-items">
      {!alerts.length && <p className="muted">No alerts at this playback time.</p>}
      {alerts.slice().reverse().map(a => {
        const report = reports.get(a.alert_id)
        return <button className="history-row" key={a.alert_id} aria-pressed={selected===a}
          onClick={() => choose(a.alert_id)}>
          <span className="badge-icon"><AlertTriangle size={17}/></span>
          <span><b>{Object.keys(a.signals)[0]}{Object.keys(a.signals).length>1 && ' +' + (Object.keys(a.signals).length-1)}</b>
          <small>{a.alert_id} · {report?.result.outcome ?? 'awaiting diagnosis'}</small></span>
          <time>{time(a.second)}</time><ChevronRight size={15}/>
        </button>
      })}
    </div>
  </section>
}

export function DiagnosisCard({alert, report, clock, end, alerts, choose, showEvidence}: Selection & {
  alert?: Alert; report?: Report; clock:number; end:number; showEvidence: (id:string) => void
}) {
  const d = report?.result
  const primary = d?.services[0]
  const top = d?.evidence.find(e => e.id===primary?.evidence_id)
  return <section className="panel diagnosis">
    <div className="panel-heading">
      <h2><Stethoscope/>Diagnosis</h2>
      {alert && <div className="picker">
        <select aria-label="Selected alert" value={alert.alert_id} onChange={e=>choose(e.target.value)}>
          {alerts.map(a=><option key={a.alert_id}>{a.alert_id}</option>)}
        </select><ChevronDown size={15}/>
      </div>}
    </div>
    {!d || !report ? <div className="empty"><Clock3/><h3>{!alert ? 'No alert selected' :
      clock===end ? 'Incomplete recording' : 'Collecting evidence'}</h3>
      <p>{!alert ? 'Play the recording or jump to the next event.' :
        clock===end ? 'The recording ended without enough follow-up data.' :
        'The earliest diagnosis for this alert is at ' + time(alert.diagnosis_due_s) + '.'}</p></div>
      : <>
        <div className="lead">
          <div className="label"><Target size={14}/>{d.outcome==='abstained' ? 'Abstained' :
            d.outcome==='tied' ? 'Tied candidates' : 'Leading candidate'}</div>
          <h3>{d.leaders.join(' / ') || 'No qualifying shift'}</h3>
          {top && primary && <div className="score"><small>Shift score</small>
            <div className="meter"><i style={{width: (primary.score ?? 0)*100+'%'}}/></div>
            <strong>{number(primary.score)}</strong>
          </div>}
        </div>
        <div className="summary">
          {top && d.outcome==='ranked' ? <p>
            <b>{top.metric}</b> {(top.change ?? 0)>0?'rose':'fell'} from {number(top.before_median)} to {number(top.after_median)}.
            The shift exceeded the {number(top.threshold)} threshold.{' '}
            <button className="ref" onClick={()=>showEvidence(top.id)}>{top.id}</button>
          </p> : <p>{d.explanation}</p>}
          <h4><CircleCheck size={15}/>Next checks</h4>
          {d.next_checks.map((step,i)=><p className="next-check" key={i}>{step.check}</p>)}
        </div>
      </>}
  </section>
}

export function Ranking({result, showEvidence, openMap}: {
  result?: Diagnosis; showEvidence:(id:string)=>void; openMap:()=>void
}) {
  const [all,setAll]=useState(false)
  const rows = result?.services ?? []
  return <section className="panel ranking">
    <div className="panel-heading"><h2><ListOrdered/>Service ranking</h2>
      <button className="text-button" onClick={openMap}>Service map <ArrowRight size={15}/></button></div>
    {!result ? <p className="muted">Rankings appear when a diagnosis is available.</p> : <>
      <div className="scroll"><table>
        <thead><tr><th>Rank</th><th>Service</th><th>Shift score</th><th>Evidence</th></tr></thead>
        <tbody>{(all ? rows : rows.slice(0,5)).map(row=>
          <tr key={row.service}>
            <td>{row.rank ?? '—'}</td>
            <td><span className="service"><Box size={15}/>{row.service}</span></td>
            <td><div className="score">
              <div className="meter"><i style={{width:(row.score ?? 0)*100+'%'}}/></div>
              {number(row.score)}
            </div></td>
            <td>{row.evidence_id ? <button className="ref" onClick={()=>showEvidence(row.evidence_id!)}>
              {row.evidence_id} <ArrowRight size={12}/></button> : row.score === null ? 'Missing' : '—'}</td>
          </tr>)}</tbody>
      </table></div>
      {rows.length>5 && <button className="toggle" onClick={()=>setAll(!all)}>
        {all?'Show fewer':'Show all '+rows.length+' services'} <ChevronDown size={15}/></button>}
    </>}
  </section>
}

export function EvidenceTable({result,focus,alert}: { result?: Diagnosis; focus:string; alert?: Alert }) {
  const [query,setQuery] = useState(focus)
  const [filter,setFilter] = useState('all')
  const [expanded,setExpanded] = useState(focus)
  const rows = (result?.evidence ?? []).filter(row =>
    (filter==='all' || row.status===filter) &&
    (row.id+' '+row.metric).toLowerCase().includes(query.trim().toLowerCase()))
  return <section className="panel evidence">
    <div className="panel-heading"><h2><FileSearch/>{alert?.alert_id ?? 'Alert'} evidence
      <span className="count">{rows.length}</span></h2></div>
    {!result ? <p className="muted">Select an alert with a completed diagnosis.</p> : <>
      <div className="filters">
        <label><Search size={16}/><input type="search" aria-label="Find metric or ID"
          value={query} onChange={e=>setQuery(e.target.value)} placeholder="Find metric or ID"/></label>
        <select aria-label="Filter evidence" value={filter} onChange={e=>setFilter(e.target.value)}>
          <option value="all">All metrics</option><option value="above_threshold">Above threshold</option>
          <option value="within_threshold">Within threshold</option><option value="insufficient_samples">Insufficient samples</option>
        </select>
        <button className="text-button" onClick={()=>{setQuery('');setFilter('all')}}>Reset</button>
      </div>
      {!rows.length && <p className="muted">No metrics match these filters.</p>}
      {rows.map(e=><div className="metric" key={e.id}>
        <button aria-label={'Evidence '+e.id+' for '+e.metric}
          aria-expanded={expanded===e.id} onClick={()=>setExpanded(e.id===expanded?'':e.id)}>
          <span className="ref">{e.id}</span><strong>{e.metric}</strong>
          <small>{e.status.replaceAll('_',' ')}</small><ChevronDown size={16}/></button>
        {expanded===e.id && <dl>
          {Object.entries({'Before median':number(e.before_median,7),'After median':number(e.after_median,7),
            'Change':number(e.change,7),'Threshold':number(e.threshold,7),'Metric score':number(e.metric_score,7),
            'Samples before / after':e.before_samples+' / '+e.after_samples}).map(([k,v])=>
            <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
        </dl>}
      </div>)}
    </>}
  </section>
}
