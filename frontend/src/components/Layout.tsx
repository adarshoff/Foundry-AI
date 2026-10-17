import { useQuery } from '@tanstack/react-query'
import {
  Box, BrainCircuit, Camera, ClipboardCheck, Command, CornerDownLeft, Factory, FileInput, FlaskConical, FolderKanban, Moon, Network, ScanSearch,
  Search, Sparkles, Sun,
} from 'lucide-react'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { NavLink, useLocation, useMatch, useNavigate } from 'react-router-dom'
import { api, currentUser } from '@/lib/api'
import { useFindings, useLatestRun, useStatus } from '@/lib/hooks'
import type { ProjectSummary } from '@/lib/types'
import { CLASS_META, cn } from '@/lib/utils'
import { GearMark, Lamp } from './brand'

function useTheme() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    try { localStorage.setItem('foundry-theme', dark ? 'dark' : 'light') } catch { /* storage unavailable */ }
  }, [dark])
  return [dark, setDark] as const
}

type Station = { op: string; path: string; label: string; sub: string; icon: typeof Factory; end?: boolean }

const STATIONS: Station[] = [
  { op: 'OP10', path: '', label: 'Control Room', sub: 'Line overview', icon: Factory, end: true },
  { op: 'OP20', path: '/documents', label: 'Intake', sub: 'Documents', icon: FileInput },
  { op: 'OP30', path: '/audit', label: 'Inspection', sub: 'Risk audit', icon: ScanSearch },
  { op: 'OP40', path: '/graph', label: 'Trace', sub: 'Knowledge graph', icon: Network },
  { op: 'OP50', path: '/viewer', label: 'Digital Twin', sub: '3D risk viewer', icon: Box },
  { op: 'OP60', path: '/actions', label: 'Rework', sub: 'Corrective actions', icon: ClipboardCheck },
  { op: 'OP70', path: '/studio', label: 'Defect Studio', sub: 'Synthetic defects', icon: Sparkles },
  { op: 'OP80', path: '/models', label: 'Model Lab', sub: 'Train & evaluate', icon: BrainCircuit },
  { op: 'OP90', path: '/inspect', label: 'Inspect', sub: 'Inspection workspace', icon: Camera },
]

type Signal = { color: string; pulse?: boolean; text?: string }

function stationSignal(op: string, s?: ProjectSummary): Signal {
  const idle = { color: 'var(--border)' }
  if (!s) return idle
  const gaps = s.potential_gaps
  switch (op) {
    case 'OP10': return s.latest_run ? { color: gaps ? 'var(--warn)' : 'var(--ok)', text: s.coverage_pct != null ? `${s.coverage_pct}%` : undefined } : idle
    case 'OP20': return s.documents.total ? { color: s.documents.failed ? 'var(--bad)' : 'var(--ok)', text: String(s.documents.total) } : idle
    case 'OP30': return s.latest_run ? { color: s.class_counts.no_matching_control ? 'var(--bad)' : gaps ? 'var(--warn)' : 'var(--ok)', pulse: s.class_counts.no_matching_control > 0, text: gaps ? `${gaps} gaps` : undefined } : idle
    case 'OP40':
    case 'OP50': return s.latest_run ? { color: 'var(--ok)' } : idle
    case 'OP70': return s.visual?.approved ? { color: 'var(--ok)', text: `${s.visual.approved} FM` } : idle
    case 'OP80':
    case 'OP90': return idle
    case 'OP60': {
      const open = s.actions.draft + s.actions.clarification_requested
      return open ? { color: 'var(--info)', text: `${open} open` } : s.actions.approved ? { color: 'var(--ok)', text: `${s.actions.approved} ok` } : idle
    }
  }
  return idle
}

/** Assembly-line navigation: stations on a moving conveyor, a pallet marks the active station. */
function AssemblyLine({ pid }: { pid: string }) {
  const location = useLocation()
  const { data: summary } = useQuery({ queryKey: ['summary', pid], queryFn: () => api.summary(pid), refetchInterval: 15_000 })
  const refs = useRef<(HTMLAnchorElement | null)[]>([])
  const [pallet, setPallet] = useState<{ left: number; width: number } | null>(null)
  const activeIndex = STATIONS.findIndex(st => {
    const full = `/p/${pid}${st.path}`
    return st.end ? location.pathname === full : location.pathname.startsWith(full)
  })
  useLayoutEffect(() => {
    const el = refs.current[activeIndex]
    const measure = () => el && setPallet({ left: el.offsetLeft, width: el.offsetWidth })
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [activeIndex])

  return (
    <nav aria-label="Assembly line" className="relative overflow-x-auto">
      <div className="relative mx-auto flex min-w-max max-w-[110rem] items-stretch gap-1 px-4 pb-3 pt-1 sm:px-6">
        {/* conveyor belt */}
        <div className="conveyor pointer-events-none absolute inset-x-4 bottom-1.5 h-1.5 rounded-full border border-border/60 sm:inset-x-6" aria-hidden />
        {pallet && activeIndex >= 0 && (
          <div
            className="pointer-events-none absolute bottom-0 h-2.5 rounded-sm bg-brand shadow-[0_0_12px_var(--glow)] transition-all duration-500 ease-out"
            style={{ left: pallet.left + 12, width: pallet.width - 24 }} aria-hidden
          />
        )}
        {STATIONS.map((st, i) => {
          const sig = stationSignal(st.op, summary)
          const Icon = st.icon
          return (
            <NavLink
              key={st.op} end={st.end} to={`/p/${pid}${st.path}`} ref={el => { refs.current[i] = el }}
              className={({ isActive }) => cn(
                'group relative flex min-w-[9.5rem] flex-1 items-center gap-2.5 rounded-xl border px-3 py-2 transition-colors',
                isActive ? 'border-brand/60 bg-brand/10' : 'border-transparent hover:border-border hover:bg-surface/70',
              )}
            >
              {({ isActive }) => (
                <>
                  <span className={cn('grid h-8 w-8 shrink-0 place-items-center rounded-lg border',
                    isActive ? 'border-brand/50 bg-brand text-brand-fg' : 'border-border bg-surface text-muted group-hover:text-text')}>
                    <Icon className="h-4 w-4" aria-hidden />
                  </span>
                  <span className="min-w-0 leading-tight">
                    <span className="flex items-center gap-1.5 font-mono text-[10px] tracking-wider text-subtle">
                      {st.op} <Lamp color={sig.color} pulse={sig.pulse} size={6} />
                      {sig.text && <span className="text-muted">{sig.text}</span>}
                    </span>
                    <span className={cn('block text-sm font-medium', isActive ? 'text-brand' : 'text-text')}>{st.label}</span>
                  </span>
                </>
              )}
            </NavLink>
          )
        })}
      </div>
    </nav>
  )
}

function AiChip() {
  const { data } = useStatus()
  if (!data) return null
  const gemini = data.llm.provider === 'gemini'
  return (
    <div title={data.llm.detail}
      className={cn('hidden items-center gap-2 rounded-full border px-3 py-1.5 text-xs md:flex',
        gemini ? 'border-g-blue/40 text-text' : 'border-warn/40 text-warn')}>
      <Sparkles className={cn('h-3.5 w-3.5', gemini ? 'text-g-yellow' : 'text-warn')} aria-hidden />
      <span className="font-medium">{gemini ? 'Gemini · Vertex AI' : 'Local rules adapter'}</span>
      <span className="text-muted">{gemini ? data.llm.model : 'Gemini not configured'}</span>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Command palette (Ctrl/Cmd + K)
// ---------------------------------------------------------------------------

type Cmd = { id: string; group: string; label: string; hint?: string; color?: string; run: () => void }

function CommandPalette({ open, onClose, pid, toggleTheme }: { open: boolean; onClose: () => void; pid?: string; toggleTheme: () => void }) {
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [index, setIndex] = useState(0)
  const projects = useQuery({ queryKey: ['projects'], queryFn: api.projects, enabled: open })
  const { latest } = useLatestRun(open && pid ? pid : '')
  const findings = useFindings(open && pid ? pid : '', latest?.id)

  const commands = useMemo<Cmd[]>(() => {
    const go = (to: string) => () => { navigate(to); onClose() }
    const list: Cmd[] = []
    if (pid) STATIONS.forEach(st => list.push({ id: st.op, group: 'Stations', label: `${st.op} · ${st.label}`, hint: st.sub, run: go(`/p/${pid}${st.path}`) }))
    list.push({ id: 'qa', group: 'Stations', label: 'QA Lab · Evaluation & metrics', run: go('/evaluation') })
    list.push({ id: 'projects', group: 'Stations', label: 'All projects', run: go('/') })
    findings.data?.forEach(v => list.push({
      id: v.finding.id, group: 'Failure modes', label: `${v.finding.fmea_key} · ${v.fmea?.failure_mode ?? ''}`,
      hint: CLASS_META[v.finding.classification].short, color: CLASS_META[v.finding.classification].color,
      run: go(`/p/${pid}/audit?run=${v.finding.run_id}&finding=${v.finding.id}`),
    }))
    projects.data?.forEach(p => list.push({ id: p.id, group: 'Projects', label: p.name, run: go(`/p/${p.id}`) }))
    list.push({ id: 'theme', group: 'Actions', label: 'Toggle light / dark', run: () => { toggleTheme(); onClose() } })
    return list
  }, [pid, findings.data, projects.data, navigate, onClose, toggleTheme])

  const filtered = commands.filter(c => (c.label + ' ' + (c.hint ?? '')).toLowerCase().includes(q.toLowerCase())).slice(0, 40)
  useEffect(() => { if (open) { setQ(''); setIndex(0) } }, [open])
  if (!open) return null
  let lastGroup = ''
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 p-4 pt-[12vh] backdrop-blur-sm" onClick={onClose}>
      <div role="dialog" aria-label="Command palette" className="panel panel-ticks fade-in w-full max-w-xl overflow-hidden shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-border px-4">
          <Search className="h-4 w-4 text-muted" aria-hidden />
          <input
            autoFocus value={q} placeholder="Jump to a station, failure mode or project…" aria-label="Search commands"
            onChange={e => { setQ(e.target.value); setIndex(0) }}
            onKeyDown={e => {
              if (e.key === 'ArrowDown') { e.preventDefault(); setIndex(i => Math.min(i + 1, filtered.length - 1)) }
              if (e.key === 'ArrowUp') { e.preventDefault(); setIndex(i => Math.max(i - 1, 0)) }
              if (e.key === 'Enter') filtered[index]?.run()
              if (e.key === 'Escape') onClose()
            }}
            className="h-12 flex-1 bg-transparent text-sm outline-none placeholder:text-subtle focus-visible:outline-none"
          />
          <kbd className="rounded border border-border px-1.5 font-mono text-[10px] text-muted">ESC</kbd>
        </div>
        <ul className="max-h-[50vh] overflow-auto p-2">
          {!filtered.length && <li className="px-3 py-6 text-center text-sm text-muted">No matches</li>}
          {filtered.map((c, i) => {
            const header = c.group !== lastGroup
            lastGroup = c.group
            return (
              <li key={c.id}>
                {header && <div className="px-3 pb-1 pt-2 font-mono text-[10px] uppercase tracking-widest text-subtle">{c.group}</div>}
                <button
                  onMouseEnter={() => setIndex(i)} onClick={c.run}
                  className={cn('flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm', i === index ? 'bg-brand/12 text-text' : 'text-muted')}
                >
                  {c.color ? <Lamp color={c.color} size={8} /> : <span className="h-2 w-2 rounded-full bg-border" />}
                  <span className="min-w-0 flex-1 truncate">{c.label}</span>
                  {c.hint && <span className="text-xs text-subtle">{c.hint}</span>}
                  {i === index && <CornerDownLeft className="h-3.5 w-3.5 text-brand" aria-hidden />}
                </button>
              </li>
            )
          })}
        </ul>
      </div>
    </div>
  )
}

function ProjectSwitcher({ pid }: { pid?: string }) {
  const navigate = useNavigate()
  const { data: projects } = useQuery({ queryKey: ['projects'], queryFn: api.projects })
  return (
    <select
      aria-label="Project"
      className="h-9 max-w-[16rem] min-w-0 truncate rounded-full border border-border bg-surface-2 px-3 text-sm text-text"
      value={pid ?? ''}
      onChange={e => navigate(e.target.value ? `/p/${e.target.value}` : '/')}
    >
      <option value="">All projects</option>
      {projects?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
  )
}

export default function Layout({ children }: { children: ReactNode }) {
  const [dark, setDark] = useTheme()
  const [palette, setPalette] = useState(false)
  const match = useMatch('/p/:pid/*')
  const pid = match?.params.pid
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette(p => !p) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <div className="flex min-h-full flex-col">
      <header className="sticky top-0 z-30 border-b border-border bg-bg/80 backdrop-blur-md">
        <div className="mx-auto flex max-w-[110rem] items-center gap-3 px-4 py-2.5 sm:px-6">
          <NavLink to="/" className="flex shrink-0 items-center gap-2.5" aria-label="Foundry AI home">
            <GearMark size={30} />
            <div className="hidden leading-tight sm:block">
              <div className="font-display text-[15px] font-semibold">Foundry <span className="text-brand">AI</span></div>
              <div className="font-mono text-[9px] uppercase tracking-[0.18em] text-subtle">Quality intelligence · 3.0</div>
            </div>
          </NavLink>
          <ProjectSwitcher pid={pid} />
          <div className="ml-auto flex items-center gap-2">
            <AiChip />
            <button onClick={() => setPalette(true)} aria-label="Open command palette"
              className="flex h-9 items-center gap-2 rounded-full border border-border px-3 text-xs text-muted hover:border-brand/50 hover:text-text">
              <Command className="h-3.5 w-3.5" /> <span className="hidden sm:inline">Search</span>
              <kbd className="hidden font-mono text-[10px] text-subtle sm:inline">Ctrl K</kbd>
            </button>
            <NavLink to="/evaluation" className={({ isActive }) => cn('flex h-9 items-center gap-1.5 rounded-full border px-3 text-xs',
              isActive ? 'border-brand/60 bg-brand/10 text-brand' : 'border-border text-muted hover:text-text')}>
              <FlaskConical className="h-3.5 w-3.5" /> <span className="hidden lg:inline">QA Lab</span>
            </NavLink>
            {!pid && (
              <NavLink to="/" end className={({ isActive }) => cn('hidden h-9 items-center gap-1.5 rounded-full border px-3 text-xs sm:flex',
                isActive ? 'border-brand/60 bg-brand/10 text-brand' : 'border-border text-muted hover:text-text')}>
                <FolderKanban className="h-3.5 w-3.5" /> Projects
              </NavLink>
            )}
            <button className="grid h-9 w-9 place-items-center rounded-full border border-border text-muted hover:text-text"
              onClick={() => setDark(d => !d)} aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'}
              title={`Signed in as ${currentUser()}`}>
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </div>
        {pid && <AssemblyLine pid={pid} />}
      </header>
      <main className="mx-auto w-full min-w-0 max-w-[110rem] flex-1 px-4 py-6 sm:px-6">{children}</main>
      <CommandPalette open={palette} onClose={() => setPalette(false)} pid={pid} toggleTheme={() => setDark(d => !d)} />
    </div>
  )
}
