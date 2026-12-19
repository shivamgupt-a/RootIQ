import { useState } from 'react'
import { Box, GitFork, ChevronDown, ExternalLink } from 'lucide-react'
import topology from '../../configs/online_boutique_topology.json'
import { number } from './replay'
import type { Alert, Diagnosis } from './replay'

const names = Array.from(new Set(topology.edges.flatMap(e => [e.caller,e.callee]))).sort()

function Links({ count, incoming }: { count:number; incoming:boolean }) {
  const id = incoming ? 'in' : 'out'
  return <svg className="links" viewBox="0 0 80 500" preserveAspectRatio="none" aria-hidden="true">
    <defs><marker id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6"
      markerHeight="6" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#9387d8"/></marker></defs>
    {Array.from({length:count}, (_,i) => {
      const y = 500 * (i+0.5) / count
      const [a,b] = incoming ? [y,250] : [250,y]
      return <path key={i} d={'M0 '+a+' C40 '+a+' 40 '+b+' 78 '+b} stroke="#9387d8"
        fill="none" strokeWidth="2" markerEnd={'url(#'+id+')'}/>
    })}
  </svg>
}

export default function ServiceMap({result, alert, history}: {
  result?:Diagnosis; alert?:Alert; history:React.ReactNode
}) {
  const [focus,setFocus] = useState(result?.leaders[0] ?? 'checkoutservice')
  const incoming = topology.edges.filter(e=>e.callee===focus).map(e=>e.caller)
  const outgoing = topology.edges.filter(e=>e.caller===focus).map(e=>e.callee)
  const nodes = [...new Set([...names,...(result?.services.map(s=>s.service) ?? [])])]
  function node(name:string) {
    const service = result?.services.find(s=>s.service===name)
    return <button key={name} className="node" aria-label={'Focus on '+name} onClick={()=>setFocus(name)}
      aria-pressed={focus===name}><Box size={16}/><strong>{name}</strong>
      <small>{service ? service.rank === null ? 'Unranked' : 'Rank '+service.rank+
        ' · '+number(service.score) : 'No score'}</small></button>
  }
  return <div className="columns">
    <section className="panel topology">
      <div className="panel-heading">
        <h2><GitFork/>Reference dependencies</h2>
        <div className="picker">
          <select aria-label="Focus service" value={focus} onChange={e=>setFocus(e.target.value)}>
            {nodes.map(n=><option key={n}>{n}</option>)}
          </select><ChevronDown size={14}/>
        </div>
      </div>
      <p>Callers and dependencies follow configured calls in the <a href={topology.source_url} target="_blank"
        rel="noreferrer">reference deployment <ExternalLink size={12}/></a>.
        These links do not confirm observed traffic. Scores use exact service names
        {result && alert ? ' from '+alert.alert_id : ' when a diagnosis is available'}.</p>
      {!names.includes(focus) && <p className="notice">No exact reference match for {focus}.</p>}
      <div className="scroll"><div className="network">
        <strong>Callers</strong><strong>Selected service</strong><strong>Dependencies</strong>
        <div>{incoming.length ? incoming.map(node) : 'None listed'}</div>
        <Links count={incoming.length} incoming/>
        <div>{node(focus)}</div>
        <Links count={outgoing.length} incoming={false}/>
        <div>{outgoing.length ? outgoing.map(node) : 'None listed'}</div>
      </div></div>
    </section>
    {history}
  </div>
}
