import { useCallback, useEffect, useState } from 'react'
import {
  Activity, AlertCircle, ArrowUpRight, BookOpen, Boxes, ChevronDown, Database,
  Download, FileSearch, GitFork, Pause, Play, RotateCcw, SkipBack, SkipForward,
} from 'lucide-react'
import { demo, exportReplay, initialClock, inspect, request, time, visible } from './replay'
import type { Recording, Replay } from './replay'
import { AlertList, DiagnosisCard, EvidenceTable, Ranking } from './Details'
import Trend from './Trend'
import ServiceMap from './ServiceMap'

const views = [
  { name: 'Investigation', icon: Activity },
  { name: 'Service map', icon: GitFork },
  { name: 'Evidence', icon: FileSearch },
] as const
type View = (typeof views)[number]['name']

function Player({ run, clock, seek, playing, setPlaying }: {
  run: Replay; clock: number; seek: (s: number) => void
  playing: boolean; setPlaying: (v: boolean) => void
}) {
  const [speed, setSpeed] = useState(10)
  const end = run.duration_s
  const position = (s: number) => (s / Math.max(1, end) * 100) + '%'
  const previous = run.events.findLast(e => e.second < clock)?.second ?? 0
  const next = run.events.find(e => e.second > clock)?.second ?? end
  useEffect(() => {
    if (!playing) return
    const start = performance.now()
    const id = window.setInterval(() => {
      const to = Math.min(end, clock + Math.floor((performance.now() - start) * speed / 1000))
      seek(to)
      if (to === end) setPlaying(false)
    }, Math.ceil(1000 / speed))
    return () => window.clearInterval(id)
    // The clock at play or speed change is the origin for this timer.
  }, [playing, speed, end, setPlaying, seek])
  function jump(s: number) {
    setPlaying(false)
    seek(s)
  }
  return <section className="panel player" aria-label="Playback controls">
    <div className="transport">
      <button aria-label="Previous event time" disabled={!clock} onClick={() => jump(previous)}><SkipBack size={16} fill="currentColor"/></button>
      <button className="play" aria-label={playing ? 'Pause' : 'Play'} disabled={!end} onClick={() => {
        if (clock === end) seek(0)
        setPlaying(!playing)
      }}>{playing ? <Pause size={17} fill="currentColor"/> : <Play size={17} fill="currentColor"/>}</button>
      <button aria-label="Next event time" disabled={clock === end} onClick={() => jump(next)}><SkipForward size={16} fill="currentColor"/></button>
    </div>
    <div className="elapsed"><strong>{time(clock)}</strong> / {time(end)}</div>
    <div className="scrub">
      <div className="track"><div style={{width:position(clock)}}/></div>
      {run.events.map(e => e.kind === 'alert' && e.second <= clock &&
        <span key={e.alert_id} className="tick" style={{left:position(e.second)}}/>)}
      <input type="range" min="0" max={end} value={clock} aria-label="Playback position"
        aria-valuetext={time(clock)} onChange={e => jump(Number(e.target.value))}/>
    </div>
    <div className="speed">
      <select aria-label="Playback speed" value={speed} onChange={e => setSpeed(Number(e.target.value))}>
        {[1,5,10,30].map(s => <option key={s} value={s}>{s}×</option>)}
      </select><ChevronDown size={14}/>
    </div>
    <button onClick={() => jump(0)} title="Restart" aria-label="Restart"><RotateCcw size={17}/></button>
  </section>
}

function Workspace({run, view, navigate, selector, synthetic}: {
  run: Replay; view: View; navigate: (page: View) => void
  selector: React.ReactNode; synthetic: boolean
}) {
  const [clock, setClock] = useState(() => initialClock(run))
  const [playing, setPlaying] = useState(false)
  const [choice, setChoice] = useState(() =>
    run.events.find(e => e.kind === 'diagnosis' && e.second === clock)?.alert_id ?? '')
  const [focus, setFocus] = useState('')
  const slice = visible(run, clock)
  const { alerts, reports, selected, report } = inspect(slice, choice)
  const result = report?.result
  const last = slice.checks.at(-1)
  const info = clock < 270 ? 'Building a reference from the first four minutes of measurements.'
    : !last?.eligible || clock - last.second >= 5 ? 'Insufficient coverage for the latest check.'
    : 'No sustained change has triggered an alert yet.'
  const seek = useCallback((second: number) => {
    setClock(second)
    setChoice('')
    setFocus('')
  }, [])
  function choose(id: string) {
    setPlaying(false)
    setChoice(id)
    setFocus('')
  }
  function showEvidence(id: string) {
    setPlaying(false)
    setFocus(id)
    navigate('Evidence')
  }
  const history = <AlertList alerts={alerts} selected={selected} reports={reports} choose={choose}/>
  return <>
    <div className="page-heading">
      <div>
        <h1>{view === 'Investigation' ? 'Incident replay' : view === 'Evidence' ? 'Metric evidence' : view}</h1>
        <div className="subtitle"><Boxes size={16}/>{synthetic ? 'Synthetic example' : 'Online Boutique'}
          <i/>{run.metrics} metrics<i/>{time(run.duration_s)} duration</div>
      </div>
      <div className="actions">{selector}
        <button className="outline" onClick={() => exportReplay(slice)} title="Download observations through the playback clock">
          <Download size={16}/>Export JSON</button>
      </div>
    </div>
    <Player run={run} clock={clock} seek={seek} playing={playing} setPlaying={setPlaying}/>
    {view === 'Investigation' && <>
      <div className="columns">
        {selected ? <Trend key={selected.alert_id + (report ? '-ready' : '')}
          alert={selected} result={result}/> :
          <section className="panel empty"><Activity/><h2>Waiting for an alert</h2><p>{info}</p></section>}
        <DiagnosisCard alert={selected} report={report} clock={clock} end={run.duration_s}
          alerts={alerts} choose={choose} showEvidence={showEvidence}/>
      </div>
      <div className="columns lower">
        <Ranking result={result} showEvidence={showEvidence} openMap={() => navigate('Service map')}/>
        {history}
      </div>
    </>}
    {view === 'Service map' && <ServiceMap key={selected?.alert_id + String(report?.second)}
      result={result} alert={selected} history={history}/>}
    {view === 'Evidence' && <div className="columns">
      <EvidenceTable key={selected?.alert_id + focus} result={result} focus={focus} alert={selected}/>
      {history}
    </div>}
    <footer>{synthetic ? 'Synthetic data' : 'Development recordings'} · Elapsed time from the first sample.
      Rankings measure relative shifts and do not establish causation.</footer>
  </>
}

export default function App({offline}: { offline?: Replay }) {
  const [catalog, setCatalog] = useState<Recording[] | null>(offline ? [] : null)
  const [index, setIndex] = useState(0)
  const [run, setRun] = useState<Replay | undefined>(offline)
  const [error, setError] = useState(false)
  const [retry, setRetry] = useState(0)
  const [view, setView] = useState<View>('Investigation')

  useEffect(() => {
    if (offline) return
    const controller = new AbortController()
    const {signal} = controller
    async function load() {
      const items = catalog ?? await request<Recording[]>('/v1/recordings', signal)
      const data = items.length
        ? await request<Replay>('/v1/recordings/' + encodeURIComponent(items[index].incident_id) + '/replay', signal)
        : await request<Replay>('/v1/replay', signal, demo())
      if (!signal.aborted) {
        setCatalog(items)
        setRun(data)
      }
    }
    load().catch(() => { if (!signal.aborted) setError(true) })
    return () => controller.abort()
  }, [index, retry, offline])

  function navigate(page: View) {
    setView(page)
    window.scrollTo(0,0)
  }
  const selector = <div className="recording">
    <Database size={16}/>
    <select aria-label="Recording" disabled={!catalog?.length} value={index} onChange={e => {
      setRun(undefined)
      setIndex(Number(e.target.value))
    }}>
      {catalog?.length ? catalog.map((r, i) => <option key={r.incident_id} value={i}>
        Recording {String(i+1).padStart(2, '0')}</option>) : <option value="0">Demo</option>}
    </select><ChevronDown size={16}/>
  </div>
  return <>
    <header><div className="wrap top">
      <div className="brand">
        <svg width="32" height="34" viewBox="0 0 34 36" aria-hidden="true">
          <path d="M17 3L30 10.5V25.5L17 33L4 25.5V10.5Z" fill="#6247ee"/>
          <path d="M10 13L17 17V25M24 13L17 17" fill="none" stroke="white" strokeWidth="2.3"/>
          {[[10,13],[24,13],[17,25]].map(([x,y]) => <circle cx={x} cy={y} r="2.6" fill="white" key={x}/>)}
        </svg>Root<span>IQ</span>
      </div>
      <nav>{views.map(({name,icon:Icon}) =>
        <button key={name} aria-current={name===view ? 'page' : undefined} onClick={() => navigate(name)}>
          <Icon size={17}/>{name}</button>)}</nav>
      <div className="meta">
        {offline ? <span>{window.location.protocol === 'file:' ? 'Offline demo' : 'Interactive demo'}</span> : <>
        <span className={error ? 'offline' : run ? 'online' : 'loading'}>
          {error ? 'Unavailable' : run ? 'API connected' : 'Connecting'}</span>
        <a href="/docs" aria-label="API docs" target="_blank" rel="noreferrer"><BookOpen size={16}/>API docs<ArrowUpRight size={14}/></a>
        </>}
      </div>
    </div></header>
    <main className="wrap">
      {error ? <section className="panel empty" role="alert"><AlertCircle/><h2>Could not load replay</h2>
        <p>Check that the RootIQ API is running, then retry.</p>
        <button className="outline" onClick={() => {
          setError(false); setIndex(0); setCatalog(null); setRetry(n => n+1)
        }}>Retry</button></section> :
        run ? <Workspace key={run.incident_id} run={run} view={view} navigate={navigate}
          selector={selector} synthetic={!catalog?.length}/> : <p role="status">Loading recording…</p>}
    </main>
  </>
}
