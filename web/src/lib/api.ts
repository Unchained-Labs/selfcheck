import type {
  CheckResult, Comparison, DiffPayload, NoteMessage, RepoRules, EngineId, Mode, Note, NoteStatus, OpenPull, Review, ReviewDetail, SendEvent,
  Run, SettingsSnapshot, SettingsValues, Severity, Status, Wakeup, WakeupSettings,
} from './types'

import type { AnalyticsData } from './analytics'

export interface RunOptions { mode?: Mode; engine?: EngineId; guidance?: string }

class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body ? { 'content-type': 'application/json', ...init?.headers } : init?.headers,
  })
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (body?.detail) detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch { /* keep the status line */ }
    throw new ApiError(res.status, detail)
  }
  if (res.status === 204) return undefined as T
  const ct = res.headers.get('content-type') ?? ''
  return (ct.includes('application/json') ? res.json() : res.text()) as Promise<T>
}

const body = (v: unknown) => ({ method: 'POST', body: JSON.stringify(v) })

export const api = {
  status: () => req<Status>('/api/status'),

  listReviews: () => req<{ reviews: Review[] }>('/api/reviews').then((r) => r.reviews),

  addReview: (
    url: string,
    opts: { watch?: boolean; review_now?: boolean; mode?: Mode; engine?: EngineId } = {},
  ) =>
    req<{ review: Review; run: Run | null }>('/api/reviews', body({ url, ...opts })),

  getReview: (id: string) => req<ReviewDetail>(`/api/reviews/${id}`),

  deleteReview: (id: string) => req<{ deleted: string }>(`/api/reviews/${id}`, { method: 'DELETE' }),

  setFlags: (
    id: string,
    flags: {
      watch?: boolean; pinned?: boolean; archived?: boolean
      mode?: Mode | ''; engine?: EngineId | ''
    },
  ) =>
    req<{ review: Review }>(`/api/reviews/${id}/flags`, {
      method: 'PATCH', body: JSON.stringify(flags), headers: { 'content-type': 'application/json' },
    }),

  sync: (id: string) =>
    req<{ review: Review; head_changed: boolean }>(`/api/reviews/${id}/sync`, { method: 'POST' }),

  diff: (id: string, refresh = false) =>
    req<DiffPayload>(`/api/reviews/${id}/diff${refresh ? '?refresh=true' : ''}`),

  blob: (id: string, path: string, side: 'new' | 'old') =>
    req<string>(`/api/reviews/${id}/blob?path=${encodeURIComponent(path)}&side=${side}`),

  setFileViewed: (id: string, path: string, viewed: boolean) =>
    req<{ file_path: string; viewed: boolean }>(
      `/api/reviews/${id}/files/viewed`,
      body({ path, viewed }),
    ),

  startRun: (id: string, opts: RunOptions = {}) =>
    req<{ run: Run }>(`/api/reviews/${id}/runs`, body({ trigger: 'manual', ...opts })),

  cancelRun: (runId: string) => req<{ run: Run }>(`/api/runs/${runId}/cancel`, { method: 'POST' }),

  getRun: (runId: string) => req<{ run: Run }>(`/api/runs/${runId}`),

  addNote: (
    id: string,
    note: {
      file: string; line_start?: number | null; line_end?: number | null
      side?: 'new' | 'old'; severity: Severity; category: string; title: string; body: string
    },
  ) => req<{ notes: Note[] }>(`/api/reviews/${id}/notes`, body({ origin: 'human', notes: [note] })),

  patchNote: (
    noteId: string,
    patch: Partial<{
      status: NoteStatus; severity: Severity; title: string; body: string
      suggestion: string; stale: boolean
    }>,
  ) =>
    req<{ note: Note }>(`/api/notes/${noteId}`, {
      method: 'PATCH', body: JSON.stringify(patch), headers: { 'content-type': 'application/json' },
    }),

  deleteNote: (noteId: string) => req<{ deleted: string }>(`/api/notes/${noteId}`, { method: 'DELETE' }),

  exportUrl: (id: string, includeResolved = false) =>
    `/api/reviews/${id}/export.md${includeResolved ? '?include_resolved=true' : ''}`,

  exportMarkdown: (id: string, includeResolved = false) =>
    req<string>(api.exportUrl(id, includeResolved)),

  sendReview: (
    id: string, review: { event: SendEvent; body: string; head_sha: string; note_ids: string[] },
  ) => req<{ inline: number; in_body: number }>(`/api/reviews/${id}/send`, body(review)),

  analytics: () => req<AnalyticsData>('/api/analytics'),

  settings: () => req<SettingsSnapshot>('/api/settings'),

  /** A null value resets that setting to its .env default. */
  updateSettings: (changes: Partial<Record<keyof SettingsValues, unknown>>) =>
    req<SettingsSnapshot>('/api/settings', {
      method: 'PATCH', body: JSON.stringify(changes), headers: { 'content-type': 'application/json' },
    }),

  secondOpinion: (id: string, opts: { engine?: EngineId; mode?: Mode } = {}) =>
    req<{ run: Run }>(`/api/reviews/${id}/second-opinion`, body(opts)),

  compare: (id: string) => req<Comparison>(`/api/reviews/${id}/compare`),

  noteMessages: (noteId: string) =>
    req<{ messages: NoteMessage[] }>(`/api/notes/${noteId}/messages`).then((r) => r.messages),

  askNote: (noteId: string, question: string, engine?: EngineId) =>
    req<{ messages: NoteMessage[] }>(`/api/notes/${noteId}/ask`, body({ question, engine }))
      .then((r) => r.messages),

  repoRules: (repo: string) =>
    req<{ rules: RepoRules }>(`/api/repo-rules?repo=${encodeURIComponent(repo)}`).then((r) => r.rules),

  allRepoRules: () => req<{ rules: RepoRules[] }>('/api/repo-rules').then((r) => r.rules),

  saveRepoRules: (repo: string, change: { rules?: string; learn?: boolean }) =>
    req<{ rules: RepoRules }>('/api/repo-rules', {
      method: 'PUT', body: JSON.stringify({ repo, ...change }), headers: { 'content-type': 'application/json' },
    }).then((r) => r.rules),

  engineModels: (id: string) =>
    req<{ models: string[]; error: string | null }>(`/api/engines/${id}/models`),

  listWakeups: () => req<{ wakeups: Wakeup[] }>('/api/wakeups').then((r) => r.wakeups),

  addWakeup: (
    url: string,
    settings: WakeupSettings & { include_existing?: boolean; provider?: string } = {},
  ) => req<{ wakeup: Wakeup }>('/api/wakeups', body({ url, ...settings })),

  updateWakeup: (id: string, settings: WakeupSettings) =>
    req<{ wakeup: Wakeup }>(`/api/wakeups/${id}`, {
      method: 'PATCH', body: JSON.stringify(settings), headers: { 'content-type': 'application/json' },
    }),

  deleteWakeup: (id: string) => req<{ deleted: string }>(`/api/wakeups/${id}`, { method: 'DELETE' }),

  checkWakeup: (id: string) => req<CheckResult>(`/api/wakeups/${id}/check`, { method: 'POST' }),

  wakeupPulls: (id: string) =>
    req<{ pulls: OpenPull[] }>(`/api/wakeups/${id}/pulls`).then((r) => r.pulls),
}

export { ApiError }
