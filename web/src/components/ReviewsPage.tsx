import { useMemo, useState } from 'react'
import {
  applyFilters, describe, lastUsed, options, peopleOf, STAGE_LABEL, stageOf, type ReviewFilters, type Stage,
} from '../lib/filters'
import { engineLabel, isRunning, MODE_LABEL, nsLabel, repoKey, VERDICT } from '../lib/labels'
import { byTime, timeAgo } from '../lib/time'
import type { Review, Severity, Status } from '../lib/types'
import { AddBar } from './AddBar'
import { Icon, Spinner } from './Icon'
import { ReviewCard } from './ReviewCard'

const SEVS: Severity[] = ['blocker', 'major', 'minor', 'question', 'nit', 'praise']
const TRIGGER: Record<string, string> = { manual: 'manual', watch: 'watch', schedule: 'wakeup', api: 'API / skill' }

const SORTS = {
  reviewed: 'Last reviewed',
  updated: 'Last updated on the forge',
  added: 'Added to selfcheck',
  serious: 'Most serious findings',
  size: 'Size of the change',
  repo: 'Repository',
  author: 'Author',
}
type SortKey = keyof typeof SORTS
type Layout = 'cards' | 'table'

const STAGES: Stage[] = ['todo', 'running', 'outdated', 'unsent', 'sent', 'over']
const STAGE_HINT: Record<Stage, string> = {
  todo: 'Open, with no finished review yet',
  running: 'A review is running now',
  outdated: 'Commits landed after the last review',
  unsent: 'Reviewed, and you have not sent it to the forge',
  sent: 'You sent a review of the latest commit',
  over: 'Merged or closed on the forge',
}

/** The time a sort orders by, or null when it is not about time. */
const sortTime: Partial<Record<SortKey, (r: Review) => string>> = {
  reviewed: lastUsed,
  updated: (r) => r.provider_updated_at || r.created_at,
  added: (r) => r.created_at,
}

function load<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const v = localStorage.getItem(key) as T
    return allowed.includes(v) ? v : fallback
  } catch {
    return fallback
  }
}
const save = (key: string, value: string) => { try { localStorage.setItem(key, value) } catch { /* private mode */ } }

/** Every tracked PR, filterable. The dashboard links here with filters set. */
export function ReviewsPage({
  reviews, status, filters, onFilters, onOpen, onAdded, onWakeup,
}: {
  reviews: Review[]
  status: Status | null
  filters: ReviewFilters
  onFilters: (f: ReviewFilters) => void
  onOpen: (id: string) => void
  onAdded: (review: Review) => void
  onWakeup: (repoKey: string) => void
}) {
  const [sort, setSortState] = useState<{ key: SortKey; desc: boolean }>(() => {
    const key = load('selfcheck.reviewsSort', Object.keys(SORTS) as SortKey[], 'reviewed')
    return { key, desc: key !== 'repo' && key !== 'author' }
  })
  const [layout, setLayoutState] = useState<Layout>(() => load('selfcheck.reviewsLayout', ['cards', 'table'], 'cards'))
  const setSort = (key: SortKey, desc: boolean) => { setSortState({ key, desc }); save('selfcheck.reviewsSort', key) }
  const setLayout = (l: Layout) => { setLayoutState(l); save('selfcheck.reviewsLayout', l) }

  const shown = useMemo(() => {
    const val = (r: Review): string | number => {
      switch (sort.key) {
        case 'reviewed': case 'updated': case 'added': return Date.parse(sortTime[sort.key]!(r)) || 0
        case 'size': return r.additions + r.deletions
        case 'serious': return (r.counts?.blocker ?? 0) * 100 + (r.counts?.major ?? 0)
        case 'repo': return `${r.namespace}/${r.project}#${String(r.number).padStart(8, '0')}`
        case 'author': return r.author.toLowerCase()
      }
    }
    return applyFilters(reviews, filters).sort((a, b) => {
      const x = val(a)
      const y = val(b)
      const c = typeof x === 'number' ? x - (y as number) : String(x).localeCompare(String(y))
      return sort.desc ? -c : c
    })
  }, [reviews, filters, sort])

  // Each stage counts what the other filters leave, so the numbers match a click.
  const stages = useMemo(() => {
    const n = {} as Record<Stage, number>
    const rest = applyFilters(reviews, { ...filters, stage: undefined })
    for (const r of rest) n[stageOf(r)] = (n[stageOf(r)] ?? 0) + 1
    return { n, all: rest.length }
  }, [reviews, filters])

  const pickers = useMemo(() => ({
    author: options(reviews, (r) => [r.author]),
    person: options(reviews, peopleOf),
    repo: options(reviews, (r) => [repoKey(r)]),
  }), [reviews])

  const chips = describe(filters, (k, v) => {
    switch (k) {
      case 'repo': return `repo ${v.split('/').slice(1).join('/')}`
      case 'author': return `by ${v}`
      case 'person': return `assigned or requested: ${v}`
      case 'severity': return `has open ${v}`
      case 'engine': return `engine ${engineLabel(v, status)}`
      case 'mode': return `depth ${MODE_LABEL[v as 'light'] ?? v}`
      case 'trigger': return `started by ${TRIGGER[v] ?? v}`
      case 'verdict': return VERDICT[v] ?? v
      case 'stage': return STAGE_LABEL[v as Stage] ?? v
      case 'state': return v
      case 'source': return v === 'wakeup' ? 'brought in by a wakeup' : 'added by hand'
      case 'since': {
        const what = filters.event === 'added' ? 'added' : filters.event === 'reviewed' ? 'reviewed' : 'active'
        const from = new Date(v).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
        return filters.until
          ? `${what} on ${new Date(v).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`
          : `${what} since ${from}`
      }
      default: return v
    }
  })

  const drop = (key: keyof ReviewFilters) => {
    const next = { ...filters }
    delete next[key]
    if (key === 'since') { delete next.until; delete next.event }
    onFilters(next)
  }

  const th = (key: SortKey, label: string, cls = '') => (
    <th className={`sortable ${cls} ${sort.key === key ? 'sorted' : ''}`}
      onClick={() => setSort(key, sort.key === key ? !sort.desc : true)}
      aria-sort={sort.key === key ? (sort.desc ? 'descending' : 'ascending') : 'none'}>
      {label}{sort.key === key && <Icon name={sort.desc ? 'chevron-down' : 'chevron-up'} size={11} />}
    </th>
  )

  const quick: { label: string; f: ReviewFilters }[] = [
    { label: 'Open', f: { state: 'open' } },
    { label: 'Has blockers', f: { severity: 'blocker' } },
    { label: 'Needs work', f: { verdict: 'needs_work' } },
    { label: 'From wakeups', f: { source: 'wakeup' } },
  ]

  const picker = (key: 'author' | 'person' | 'repo', any: string, text = (v: string) => v) => (
    <select className={`input sm ${filters[key] ? 'set' : ''}`} value={filters[key] ?? ''} aria-label={any}
      onChange={(e) => onFilters({ ...filters, [key]: e.target.value || undefined })}>
      <option value="">{any}</option>
      {filters[key] && !pickers[key].some((o) => o.value === filters[key]) &&
        <option value={filters[key]}>{text(filters[key]!)}</option>}
      {pickers[key].map((o) => <option key={o.value} value={o.value}>{text(o.value)} ({o.count})</option>)}
    </select>
  )

  const at = sortTime[sort.key]
  const cardGroups = at ? byTime(shown, at) : [{ label: '', items: shown }]

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1><Icon name="pr" size={20} /> Reviews</h1>
          <p className="muted">Every pull request selfcheck tracks, and what each one still needs from you.</p>
        </div>
      </header>

      <AddBar compact onAdded={onAdded} onWakeup={onWakeup} />

      <div className="stage-tabs" role="group" aria-label="What each pull request needs">
        <button className={filters.stage ? '' : 'on'} aria-pressed={!filters.stage}
          onClick={() => onFilters({ ...filters, stage: undefined })}>All <span>{stages.all}</span></button>
        {STAGES.filter((s) => stages.n[s] || filters.stage === s).map((s) => (
          <button key={s} className={`${s} ${filters.stage === s ? 'on' : ''}`} title={STAGE_HINT[s]}
            aria-pressed={filters.stage === s} onClick={() => onFilters({ ...filters, stage: s })}>
            {STAGE_LABEL[s]} <span>{stages.n[s] ?? 0}</span>
          </button>
        ))}
      </div>

      <div className="filter-bar">
        <div className="input-icon search">
          <Icon name="search" size={14} />
          <input
            className="input"
            placeholder="Search title, repo, number or author…"
            value={filters.q ?? ''}
            onChange={(e) => onFilters({ ...filters, q: e.target.value || undefined })}
          />
        </div>
        {picker('author', 'Any author')}
        {picker('person', 'Any reviewer or assignee')}
        {picker('repo', 'Any repository', (v) => v.split('/').slice(-2).join('/'))}
        <div className="quick-filters">
          {quick.map((q) => {
            const on = Object.entries(q.f).every(([k, v]) => filters[k as keyof ReviewFilters] === v)
            return (
              <button key={q.label} className={`btn sm ${on ? 'on' : ''}`}
                onClick={() => onFilters(on
                  ? Object.fromEntries(Object.entries(filters).filter(([k]) => !(k in q.f)))
                  : { ...filters, ...q.f })}>
                {q.label}
              </button>
            )
          })}
        </div>
      </div>

      {chips.length > 0 && (
        <div className="filter-chips">
          {chips.map((c) => (
            <button key={c.key} className="fchip" onClick={() => drop(c.key)} title="Remove this filter">
              {c.text} <Icon name="x" size={11} />
            </button>
          ))}
          <button className="btn ghost xs" onClick={() => onFilters({})}>Clear all</button>
        </div>
      )}

      <div className="list-bar">
        <span><strong>{shown.length}</strong> of {reviews.length} pull request{reviews.length === 1 ? '' : 's'}</span>
        <span className="spacer" />
        <label className="sort-by">Sort by{' '}
          <select className="input sm" value={sort.key}
            onChange={(e) => { const k = e.target.value as SortKey; setSort(k, k !== 'repo' && k !== 'author') }}>
            {Object.entries(SORTS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </label>
        <button className="icon-btn" onClick={() => setSort(sort.key, !sort.desc)}
          aria-label="Reverse the order" title={sort.desc ? 'Descending' : 'Ascending'}>
          <Icon name={sort.desc ? 'arrow-down' : 'arrow-up'} size={14} />
        </button>
        <div className="seg xs" role="radiogroup" aria-label="Layout">
          {(['cards', 'table'] as const).map((l) => (
            <button key={l} role="radio" aria-checked={layout === l} className={layout === l ? 'on' : ''}
              onClick={() => setLayout(l)}>{l === 'cards' ? 'Cards' : 'Table'}</button>
          ))}
        </div>
      </div>

      {layout === 'cards' && shown.length > 0 && cardGroups.map((g) => (
        <section key={g.label} className="card-group">
          {g.label && <h2 className="time-head">{g.label} <span className="repo-count">{g.items.length}</span></h2>}
          <div className="pr-cards">
            {g.items.map((r) => (
              <ReviewCard key={r.id} r={r} status={status} onOpen={onOpen}
                onAuthor={(author) => onFilters({ ...filters, author })} />
            ))}
          </div>
        </section>
      ))}

      {(layout === 'table' || !shown.length) && <div className="dcard flush">
        {shown.length ? (
          <div className="table-scroll">
            <table className="dtab rows">
              <thead>
                <tr>
                  <th />
                  {th('repo', 'Pull request')}
                  {th('author', 'Author')}
                  <th>Verdict</th>
                  {th('serious', 'Open findings')}
                  <th>Last run</th>
                  {th('reviewed', 'Reviewed', 'num')}
                  {th('added', 'Added', 'num')}
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => {
                  const run = r.latest_run
                  return (
                    <tr key={r.id} onClick={() => onOpen(r.id)} tabIndex={0}
                      onKeyDown={(e) => e.key === 'Enter' && onOpen(r.id)}>
                      <td><span className={`state-dot ${r.draft ? 'draft' : r.state}`} title={r.draft ? 'draft' : r.state} /></td>
                      <td className="pr-cell">
                        <span className="truncate pr-title">{r.title || r.url}</span>
                        <span className="faint pr-sub">{nsLabel(r)}/<b>{r.project}</b> #{r.number}{r.repo_watch_id && <> · <Icon name="alarm" size={11} /></>}</span>
                      </td>
                      <td>{r.author}</td>
                      <td>
                        {run && isRunning(run.status)
                          ? <span className="running-tag"><Spinner size={11} /> reviewing</span>
                          : run?.verdict ? <span className={`verdict-tag ${run.verdict}`}>{VERDICT[run.verdict]}</span>
                            : run?.status === 'failed' ? <span className="faint">failed</span>
                              : <span className="faint">—</span>}
                      </td>
                      <td>
                        {r.counts?.open ? (
                          <span className="sev-pills">
                            {SEVS.filter((s) => (r.counts?.[s] ?? 0) > 0).map((s) => (
                              <span key={s} className={`sev-pill sev-${s}`} title={`${r.counts![s]} ${s}`}>{r.counts![s]}</span>
                            ))}
                          </span>
                        ) : run?.status === 'done' ? <span className="clean"><Icon name="check" size={11} /> clean</span> : <span className="faint">—</span>}
                      </td>
                      <td className="faint">{run ? `${engineLabel(run.engine, status)} · ${MODE_LABEL[run.mode] ?? run.mode}` : '—'}</td>
                      <td className="num faint">{run ? timeAgo(run.created_at) : 'never'}</td>
                      <td className="num faint">{timeAgo(r.created_at)}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-inline">
            <Icon name="search" size={20} />
            <span>No pull request matches these filters.</span>
            <button className="btn sm" onClick={() => onFilters({})}>Clear filters</button>
          </div>
        )}
      </div>}
    </div>
  )
}
