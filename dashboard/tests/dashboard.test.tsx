// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from '../src/App'
import { visible, type Alert, type Replay, type Report } from '../src/replay'

const id = 'inc_' + 'a'.repeat(32)
const alert: Alert = {
  kind:'alert', alert_id:'A001', second:270, estimated_onset_s:240, diagnosis_due_s:420,
  signals: {checkoutservice_cpu:{direction:'up',reference_median:1, threshold:0.6, bin_medians:[5,5,5,5,5,5]}}
}
const diagnosis: Report = {
  kind:'diagnosis', alert_id:'A001', second:420, result:{
    leaders:['checkoutservice'], outcome:'ranked', window_seconds:180, trend_bin_seconds:10,
    explanation:'CPU increased.',
    services:[{service:'checkoutservice',rank:1,evidence_id:'E001',score:0.9}],
    evidence:[{id:'E001',metric:'checkoutservice_cpu',service:'checkoutservice',before_median:1,after_median:5,
      before_samples:180,after_samples:180,change:4,threshold:0.15,metric_score:0.9,
      status:'above_threshold',trend:[...Array(18).fill(1),...Array(18).fill(5)]}],
    next_checks:[{check:'Inspect the CPU load.'}]
  }
}
const recording = {incident_id:id, duration_s:500, metrics:1}
const replay: Replay = {...recording,checks:[],events:[alert,diagnosis]}
const reply = (data:unknown) => ({ok:true,json:async()=>data})
const button = (name:string) => screen.getByRole('button',{name})
const clock = () => screen.getByRole('slider',{name:'Playback position'})
const move = (value:number) => fireEvent.change(clock(),{target:{value:String(value)}})

beforeEach(()=>{
  vi.stubGlobal('scrollTo',vi.fn())
  vi.stubGlobal('fetch',vi.fn(async (url:string)=>reply(url.endsWith('/recordings')?[recording]:replay)))
})
afterEach(()=>{
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('replays an embedded sample over HTTP without contacting an API',()=>{
  render(<App offline={replay}/>)
  expect(screen.getByText('Interactive demo')).toBeTruthy()
  expect(screen.getByText(/Synthetic example/)).toBeTruthy()
  expect(screen.queryByText('API docs')).toBeNull()
  expect(screen.getByText('Inspect the CPU load.')).toBeTruthy()
  move(419)
  expect(screen.queryByText('Inspect the CPU load.')).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
})

it('uses FastAPI and never displays future diagnoses after rewinding',async()=>{
  render(<App/>)
  await screen.findByText('Inspect the CPU load.')
  expect(vi.mocked(fetch).mock.calls.map(args=>args[0])).toEqual(['/v1/recordings','/v1/recordings/'+id+'/replay'])
  expect(clock().getAttribute('aria-valuenow') ?? (clock() as HTMLInputElement).value).toBe('420')
  move(419)
  expect(screen.queryByText('Inspect the CPU load.')).toBeNull()
  expect(screen.getByText('Collecting evidence')).toBeTruthy()
  expect(screen.getByRole('slider',{name:'checkoutservice_cpu · trigger trend'})).toBeTruthy()
  move(269)
  expect(screen.getByText('Waiting for an alert')).toBeTruthy()
  fireEvent.click(button('Next event time'))
  expect(screen.getByText('Collecting evidence')).toBeTruthy()
  fireEvent.click(button('Next event time'))
  expect(screen.getByText('Inspect the CPU load.')).toBeTruthy()
  fireEvent.click(button('Restart'))
  expect((clock() as HTMLInputElement).value).toBe('0')
})

it('plays, pauses, changes speed and stops at the end',async()=>{
  render(<App/>)
  await screen.findByText('Inspect the CPU load.')
  vi.useFakeTimers()
  fireEvent.change(screen.getByLabelText('Playback speed'), {target:{value:'1'}})
  fireEvent.click(button('Play'))
  act(()=>vi.advanceTimersByTime(1000))
  expect((clock() as HTMLInputElement).value).toBe('421')
  fireEvent.click(button('Pause'))
  act(()=>vi.advanceTimersByTime(2000))
  expect((clock() as HTMLInputElement).value).toBe('421')
  move(499)
  fireEvent.click(button('Play'))
  act(()=>vi.advanceTimersByTime(1000))
  expect(button('Play')).toBeTruthy()
})

it('opens evidence by ID and navigates the reference call graph',async()=>{
  render(<App/>)
  await screen.findByText('Inspect the CPU load.')
  fireEvent.click(screen.getAllByText('E001')[0])
  expect(screen.getByText('180 / 180')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Find metric or ID'),{target:{value:'other'}})
  expect(screen.getByText('No metrics match these filters.')).toBeTruthy()
  fireEvent.click(button('Reset'))
  expect(button('Evidence E001 for checkoutservice_cpu')).toBeTruthy()
  fireEvent.click(button('Service map'))
  expect(screen.getByText('Reference dependencies')).toBeTruthy()
  fireEvent.click(button('Focus on cartservice'))
  expect(button('Focus on redis-cart')).toBeTruthy()
})

it('uses both events when a confirmation coincides with a different diagnosis', async()=>{
  const simultaneous = {...alert,alert_id:'A002',second:420,estimated_onset_s:390,diagnosis_due_s:570}
  vi.stubGlobal('fetch',vi.fn().mockResolvedValueOnce(reply([recording]))
    .mockResolvedValueOnce(reply({...replay,events:[alert,simultaneous,diagnosis]})))
  render(<App/>)
  await screen.findByText('Inspect the CPU load.')
  fireEvent.change(screen.getByLabelText('Selected alert'), {target:{value:'A002'}})
  expect(screen.getByText('Collecting evidence')).toBeTruthy()
  move(500)
  expect(screen.getByText('Incomplete recording')).toBeTruthy()
})

it('shows the diagnosis reached by stepping past an overlapping alert',()=>{
  const later = {...alert,alert_id:'A002',second:360,estimated_onset_s:330,diagnosis_due_s:510}
  render(<App offline={{...replay,events:[alert,later,diagnosis]}}/>)
  const choice=()=> (screen.getByLabelText('Selected alert') as HTMLSelectElement).value
  fireEvent.click(button('Previous event time'))
  expect(choice()).toBe('A002')
  expect(screen.getByText('Collecting evidence')).toBeTruthy()
  fireEvent.click(button('Next event time'))
  expect(choice()).toBe('A001')
  expect(screen.getByText('Inspect the CPU load.')).toBeTruthy()
  move(421)
  expect(choice()).toBe('A001')
  move(419)
  expect(choice()).toBe('A002')
  expect(screen.queryByText('Inspect the CPU load.')).toBeNull()
})

it('retries failed requests and labels the fresh-checkout sample', async()=>{
  const mock = vi.fn().mockRejectedValueOnce(new Error()).mockResolvedValueOnce(reply([]))
    .mockResolvedValueOnce(reply(replay))
  vi.stubGlobal('fetch',mock)
  render(<App/>)
  fireEvent.click(await screen.findByText('Retry'))
  await screen.findByText('Inspect the CPU load.')
  expect(screen.getByText(/Synthetic example/)).toBeTruthy()
  expect(mock.mock.calls[2][0]).toBe('/v1/replay')
  expect(mock.mock.calls[2][1].method).toBe('POST')
})

it('keeps hidden events and later checks out of the JSON export',()=>{
  const slice=visible({...replay, checks:[{second:425,confirmed:1,eligible:1}]},419)
  expect(slice.duration_s).toBe(419)
  expect(slice.events).toEqual([alert])
  expect(slice.checks).toEqual([])
  expect(replay.events).toHaveLength(2)
})
