import { reviewersOf, STAGE_LABEL, stageOf } from '../lib/filters'
import { engineLabel, forgeName, MODE_LABEL, nsLabel, VERDICT } from '../lib/labels'
import { duration, timeAgo } from '../lib/time'
import type { Review, Severity, Status } from '../lib/types'
import { Icon, Spinner } from './Icon'
import { EVENTS } from './SendReview'

const SEVS: Severity[] = ['blocker', 'major', 'minor', 'question', 'nit', 'praise']

/** Summaries are Markdown; a two-line excerpt only wants the words. */
const plain = (md: string) => md.replace(/^#+\s.*$/gm, '').replace(/[`*]/g, '').replace(/\s+/g, ' ').trim()

/** One pull request: what it is, what the review said, and what is left to do. */
export function ReviewCard({ r, status, onOpen, onAuthor }: {
  r: Review
  status: Status | null
  onOpen: (id: string) => void
  onAuthor: (author: string) => void
}) {
  const run = r.latest_run
  const stage = stageOf(r)
  const reviewers = reviewersOf(r)
  const findings = SEVS.filter((s) => (r.counts?.[s] ?? 0) > 0)
  const state = r.draft ? 'draft' : r.state
  const excerpt = run?.status === 'failed' ? `Review failed: ${run.error || 'no reason given'}`
    : run?.status === 'done' ? plain(run.summary) : ''

  return (
    <article className={`pr-card ${stage}`}>
      <header>
        <span className={`chip xs ${state}`}>{state}</span>
        <span className="pr-card-repo truncate" title={`${r.host}/${r.namespace}/${r.project}`}>
          {nsLabel(r)}/<b>{r.project}</b> #{r.number}
        </span>
        {r.repo_watch_id && <Icon name="alarm" size={12} className="faint" title="Brought in by a wakeup" />}
        <span className="spacer" />
        {r.provider !== 'local' && (
          <a href={r.url} target="_blank" rel="noreferrer" title={`Open on ${forgeName(r.provider)}`}>
            {forgeName(r.provider)} <Icon name="external" size={11} />
          </a>
        )}
        <span className={`stage-tag ${stage}`}>{stage === 'running' && <Spinner size={11} />}{STAGE_LABEL[stage]}</span>
      </header>

      <h3><button onClick={() => onOpen(r.id)}>{r.title || r.url}</button></h3>

      <div className="pr-card-meta">
        {r.author && <button className="link" onClick={() => onAuthor(r.author)} title={`Only ${r.author}`}>{r.author}</button>}
        <span className="branches mono truncate" title={`${r.head_ref} into ${r.base_ref}`}>
          <Icon name="branch" size={12} /> {r.head_ref} → {r.base_ref}
        </span>
        <span className="mono size" title={`${r.changed_files} files changed`}>
          <span className="add">+{r.additions}</span> <span className="del">−{r.deletions}</span> · {r.changed_files} file{r.changed_files === 1 ? '' : 's'}
        </span>
      </div>

      {excerpt && <p className={`excerpt ${run?.status === 'failed' ? 'failed' : ''}`}>{excerpt}</p>}

      <div className="pr-card-result">
        {run?.verdict && <span className={`verdict-tag ${run.verdict}`}>{VERDICT[run.verdict]}</span>}
        {findings.map((s) => (
          <span key={s} className={`finding-count sev-${s}`}><b>{r.counts![s]}</b> {s}</span>
        ))}
        {run?.status === 'done' && !findings.length && <span className="clean"><Icon name="check" size={12} /> no open findings</span>}
      </div>

      <footer>
        {run
          ? <span title={run.created_at}>{run.status === 'done' ? 'Reviewed' : run.status === 'failed' ? 'Failed' : 'Started'} {timeAgo(run.created_at)} · {engineLabel(run.engine, status)} · {MODE_LABEL[run.mode] ?? run.mode}{run.duration_ms ? ` · ${duration(run.duration_ms)}` : ''}</span>
          : <span>Added {timeAgo(r.created_at)}</span>}
        {r.provider_updated_at && <span title={r.provider_updated_at}>Updated {timeAgo(r.provider_updated_at)}</span>}
        {r.last_sent && <span>{EVENTS.find((e) => e.id === r.last_sent!.event)?.sent} {timeAgo(r.last_sent.created_at)}</span>}
        {reviewers.length > 0 && <span className="truncate" title={reviewers.join(', ')}>Reviewers: {reviewers.join(', ')}</span>}
      </footer>
    </article>
  )
}
