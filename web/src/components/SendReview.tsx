import { useState } from 'react'
import { api } from '../lib/api'
import { forgeName, prWord } from '../lib/labels'
import { noteLocation, summaryToMarkdown } from '../lib/noteText'
import { timeAgo } from '../lib/time'
import type { Note, Review, Run, SendEvent, SentReview } from '../lib/types'
import { Icon, Spinner } from './Icon'

export const EVENTS: { id: SendEvent; label: string; action: string; sent: string }[] = [
  { id: 'comment', label: 'Comment', action: 'Send comments to', sent: 'Commented' },
  { id: 'approve', label: 'Approve', action: 'Approve on', sent: 'Approved' },
  { id: 'request_changes', label: 'Request changes', action: 'Request changes on', sent: 'Requested changes' },
]

/** The one place selfcheck writes to a forge: you read it, then you send it. */
export function SendReview({
  review, run, notes, lastSent, sendAs, onClose, onSent, onRefused,
}: {
  review: Review
  run: Run | null
  notes: Note[]
  lastSent: SentReview | null
  sendAs: string
  onClose: () => void
  onSent: (message: string) => void
  onRefused: () => void
}) {
  const [event, setEvent] = useState<SendEvent>('comment')
  const [text, setText] = useState(() => (run?.status === 'done' ? summaryToMarkdown(run, review) : ''))
  // Fixed when the dialog opens: you send what you read, not what arrived since.
  const [shown] = useState(notes)
  const [headSha] = useState(review.head_sha)
  const [picked, setPicked] = useState(() => new Set(notes.map((n) => n.id)))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const forge = forgeName(review.provider)
  const choice = EVENTS.find((e) => e.id === event)!

  const toggle = (id: string) => setPicked((prev) => {
    const next = new Set(prev)
    if (!next.delete(id)) next.add(id)
    return next
  })

  const send = async () => {
    setBusy(true)
    setError('')
    try {
      await api.sendReview(review.id, {
        event, body: text, head_sha: headSha, note_ids: shown.filter((n) => picked.has(n.id)).map((n) => n.id),
      })
      onSent(`${choice.sent} on ${forge}`)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      onRefused()
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal wide" role="dialog" aria-modal="true" aria-label="Send review">
        <h2><Icon name="note" size={16} /> Send review to {forge}</h2>
        <div className="content">
          {error && <div className="banner err" role="alert">{error}</div>}
          {lastSent && (
            <span className="hint">
              {EVENTS.find((e) => e.id === lastSent.event)?.sent} from here {timeAgo(lastSent.created_at)}, at{' '}
              <span className="mono">{lastSent.head_sha.slice(0, 8)}</span>.
            </span>
          )}

          <div className="seg full" role="group" aria-label="Verdict">
            {EVENTS.map((e) => (
              <button key={e.id} className={event === e.id ? 'on' : ''} aria-pressed={event === e.id} onClick={() => setEvent(e.id)}>
                {e.label}
              </button>
            ))}
          </div>
          {event === 'request_changes' && review.provider === 'gitlab' && (
            <span className="hint">If your GitLab plan or role cannot request changes, GitLab records a plain review instead.</span>
          )}

          <div className="field">
            <label htmlFor="send-body">Message{event === 'approve' ? ' (optional)' : ''}</label>
            <textarea id="send-body" className="input mono" rows={10} autoFocus value={text} onChange={(e) => setText(e.target.value)} />
          </div>

          {!!shown.length && (
            <div className="field" role="group" aria-label="Findings to send">
              <div className="row">
                <span>{picked.size} of {shown.length} open notes</span>
                <span className="spacer" />
                <button className="btn xs" onClick={() => setPicked(new Set(picked.size ? [] : shown.map((n) => n.id)))}>
                  {picked.size ? 'None' : 'All'}
                </button>
              </div>
              <div className="send-notes">
                {shown.map((n) => (
                  <label key={n.id} className="check-label" title={n.body}>
                    <input type="checkbox" checked={picked.has(n.id)} onChange={() => toggle(n.id)} />
                    <span className={`sev-chip sev-${n.severity}`}><span className="dot" />{n.severity}</span>
                    <span className="truncate">{n.title || n.body}</span>
                    <span className="mono faint truncate">{noteLocation(n)}</span>
                  </label>
                ))}
              </div>
              <span className="hint">Each goes on its line; one whose line is not in the diff goes in the message.</span>
            </div>
          )}
        </div>
        <div className="foot">
          <span className="faint">Posted as {sendAs ? <strong>{sendAs}</strong> : 'you'}, at <span className="mono">{headSha.slice(0, 8)}</span></span>
          <span className="spacer" />
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || (event !== 'approve' && !text.trim())} onClick={() => void send()}>
            {busy ? <Spinner size={12} /> : <Icon name="check" size={13} />} {choice.action} {forge} {prWord(review.provider)}
          </button>
        </div>
      </div>
    </div>
  )
}
