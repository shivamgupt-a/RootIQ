import { useRef, useState } from 'react'
import { ChartNoAxesCombined, ChevronDown, Maximize2, X } from 'lucide-react'
import { number, time } from './replay'
import type { Alert, Diagnosis } from './replay'

interface Series {
  name: string; start: number; step: number; values: (number | null)[]
  baseline: number; after: number | null; threshold: number; trigger: boolean
}

function Chart({series, expanded=false}: { series: Series; expanded?: boolean }) {
  const [hover, setHover] = useState<number | null>(null)
  const {start, step, values, baseline, trigger} = series
  const good = values.filter(n => n !== null)
  const low = Math.min(0, ...good, baseline)
  const high = Math.max(0, ...good, baseline)
  const stride = (high - low || 1) / 4
  const power = Math.pow(10, Math.floor(Math.log10(stride)))
  const unit = ([1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(v => power*v >= stride) ?? 10)*power
  const min = Math.floor(low / unit) * unit
  const count = Math.max(2, Math.ceil((high-min)/unit))
  const y = (n:number) => 100 - (n-min)*100/(count*unit)
  const x = (i:number) => (i+0.5)*100/values.length
  const id = expanded ? 'big-area' : 'area'
  const sections: string[][] = []
  values.forEach((n,i) => {
    if (n === null) return
    if (i === 0 || values[i-1] === null) sections.push([])
    sections.at(-1)!.push(x(i) + ',' + y(n))
  })
  const index = hover === null ? null : Math.min(hover, values.length-1)
  const ticks = Array.from({length:7}, (_,i) => time(start+i*step*values.length/6))
  return <>
    <div className="legend">
      <span><i/>{step}s median</span><span><i/>Reference median</span>
      {!trigger && <span><i/>Estimated onset</span>}
    </div>
    <div className="chart">
      <div className="plot" tabIndex={0} role="slider" aria-label={series.name + ' trend'}
        aria-valuemin={0} aria-valuemax={values.length-1} aria-valuenow={index ?? 0}
        aria-valuetext={time(start+(index ?? 0)*step) + ' ' + number(values[index ?? 0])}
        onBlur={() => setHover(null)} onPointerLeave={() => setHover(null)}
        onFocus={() => setHover(i => i ?? 0)}
        onKeyDown={e => {
          if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault()
            setHover(Math.max(0,Math.min(values.length-1,(index ?? 0)+(e.key === 'ArrowLeft' ? -1 : 1))))
          }
        }}
        onPointerMove={e => {
          const rect = e.currentTarget.getBoundingClientRect()
          setHover(Math.max(0,Math.floor((e.clientX-rect.left)/rect.width*values.length)))
        }}>
        {Array.from({length:count+1},(_,i) => <div className="gridline" key={i}
          style={{top: 100-i*100/count+'%'}}><span>{number(min+i*unit,3)}</span></div>)}
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
            <stop stopColor="#7255ff" stopOpacity=".28"/><stop offset="1" stopColor="#7255ff" stopOpacity=".025"/>
          </linearGradient></defs>
          <path d={'M0,'+y(baseline)+' H100'} stroke="#8593ae" strokeWidth="1.5"
            strokeDasharray="5 4" vectorEffect="non-scaling-stroke"/>
          {sections.map((points,i) => <g key={i}>
            <polygon fill={'url(#'+id+')'} points={points.join(' ') + ' ' +
              points.at(-1)!.split(',')[0] + ',100 ' + points[0].split(',')[0] + ',100'}/>
            <polyline points={points.join(' ')} fill="none" stroke="#6947ee" vectorEffect="non-scaling-stroke"
              strokeWidth="2.6" strokeLinejoin="round" strokeLinecap="round"/>
          </g>)}
        </svg>
        {values.map((value,i) => value !== null && (trigger || i===values.length-1 ||
          (values[i-1] == null && values[i+1] == null)) &&
          <i key={i} className="point" style={{left:x(i)+'%',top:y(value)+'%'}}/>)}
        {!trigger && <div className="onset"><span>{time(start+values.length*step/2)}</span></div>}
        {index !== null && <div className="cursor" style={{left:x(index)+'%'}}>
          {values[index] !== null && <i className="point" style={{top:y(values[index])+'%'}}/>}
          <div className="tip" style={index >= values.length/2 ? {right:10} : {left:10}}>
            {time(start+index*step)} – {time(start+(index+1)*step)}
            <strong>{values[index] === null ? 'No samples' : number(values[index],6)}</strong>
          </div>
        </div>}
        <div className="time-axis">{ticks.map(t => <span key={t}>{t}</span>)}</div>
      </div>
    </div>
  </>
}

export default function Trend({alert, result}: {alert:Alert; result?:Diagnosis}) {
  const [metric,setMetric] = useState('')
  const modal = useRef<HTMLDialogElement>(null)
  const series: Series[] = []
  if (result) {
    for (const service of result.services) {
      const row = result.evidence.find(v => v.id === service.evidence_id)
      if (row?.trend && row.before_median !== null && row.threshold !== null)
        series.push({name: row.metric, start: alert.estimated_onset_s-result.window_seconds,
          values:row.trend, step:result.trend_bin_seconds, baseline:row.before_median,
          after:row.after_median,threshold:row.threshold,trigger:false})
    }
  }
  for (const [name,signal] of Object.entries(alert.signals)) {
    series.push({name:name + ' · trigger', values:signal.bin_medians, start:alert.estimated_onset_s,
      step:(alert.second-alert.estimated_onset_s)/signal.bin_medians.length, baseline:signal.reference_median,
      after:null,threshold:signal.threshold, trigger:true})
  }
  const active = series.find(s => s.name === metric) ?? series[0]
  if (!active) return <section className="panel empty">No trend available</section>
  const delta = active.after === null ? null : active.after-active.baseline
  return <section className="panel trend">
    <div className="panel-heading">
      <h2><ChartNoAxesCombined/>Metric trend</h2>
      <div className="chart-actions">
        <div className="picker">
          <select aria-label="Metric" value={active.name} onChange={e=>setMetric(e.target.value)}>
            {series.map(s => <option key={s.name}>{s.name}</option>)}
          </select><ChevronDown size={15}/>
        </div>
        <button aria-label="Expand chart" onClick={()=>modal.current?.showModal()}><Maximize2 size={16}/></button>
      </div>
    </div>
    <Chart key={active.name} series={active}/>
    <div className="stats">
      <div><small>{active.trigger ? 'Reference median' : 'Before median'}</small><strong>{number(active.baseline)}</strong></div>
      <div><small>{active.trigger ? 'Latest bin' : 'After median'}</small><strong>
        {number(active.trigger ? active.values.at(-1) ?? null : active.after)}</strong></div>
      {delta !== null && <div><small>Change</small><strong className="accent">{delta>0?'+':''}{number(delta)}</strong></div>}
      <div><small>Threshold</small><strong>{number(active.threshold)}</strong></div>
    </div>
    <dialog ref={modal}>
      <div className="panel-heading"><h2>{active.name}</h2>
        <button aria-label="Close chart" onClick={()=>modal.current?.close()}><X/></button></div>
      <Chart series={active} expanded/>
    </dialog>
  </section>
}
