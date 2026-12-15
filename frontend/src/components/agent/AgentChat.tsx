import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { Link } from 'react-router'
import { isStaleApproval, useApprove, useReject, useSendMessage, useSession, type ChatMessage } from '../../api/agent'
import { ApiError } from '../../api/client'
import type { DocumentDetail } from '../../api/documents'
import { changesSinceLastRequest } from '../../lib/agentChanges'
import { formatMoney } from '../../lib/format'
import StatusBadge from '../StatusBadge'
import { DuplicatePanel } from '../document/DocumentPanels'
import AgentMarkdown from './AgentMarkdown'
import ApprovalCard from './ApprovalCard'
import ToolSteps from './ToolSteps'

const REVIEW_PROMPT = 'Please review this document and tell me what is missing or wrong.'
const CONTINUE_PROMPT = 'Please continue.'
const MAX_MESSAGE = 2000 // the backend refuses longer messages

type Outcome = { tone: 'success' | 'info' | 'warning' | 'error'; title: string; text?: string }
const TONES: Record<Outcome['tone'], string> = {
  success: 'border-green-300 bg-green-50 text-green-800',
  info: 'border-slate-300 bg-white text-slate-800',
  warning: 'border-amber-400 bg-amber-50 text-amber-900',
  error: 'border-red-300 bg-red-50 text-red-800',
}

function sendErrorTitle(error: Error): string {
  if (!(error instanceof ApiError)) return 'The agent could not answer.'
  if (error.status === 0) return 'Could not reach the backend.'
  if (error.status === 503) return "The agent's AI model is busy or unavailable right now."
  if (error.status === 422) return 'That message was refused.'
  return 'The agent could not answer.'
}

/** One chat message. Every text is rendered as plain text (React escapes it): a document or a message can hold anything, even HTML or instructions. */
function Message({ message, canContinue, onContinue }: { message: ChatMessage; canContinue: boolean; onContinue: () => void }) {
  if (message.role === 'note') {
    return <p className="text-center text-xs break-words text-slate-500">ℹ️ {message.content}</p>
  }
  const mine = message.role === 'user'
  return (
    <div className={`flex ${mine ? 'justify-end' : 'justify-start'}`}>
      <div className={`min-w-0 max-w-[90%] rounded-lg border p-3 ${mine ? 'border-blue-200 bg-blue-50' : 'border-slate-200 bg-white'}`}>
        <p className="text-xs font-medium text-slate-500">{mine ? 'You' : 'Agent'}</p>
        {/* only the agent's own reply is Markdown; what the user typed stays plain text */}
        <div className="mt-1">{mine ? <p className="whitespace-pre-wrap break-words">{message.content}</p> : <AgentMarkdown text={message.content} />}</div>
        <ToolSteps steps={message.tool_trace ?? []} />
        {message.limit_reached && (
          <div role="status" className="mt-2 rounded border border-amber-300 bg-amber-50 p-2 text-sm text-amber-900">
            <p>The agent stopped because it reached its limit of steps for one message. It may not be finished.</p>
            {canContinue && (
              <button type="button" onClick={onContinue} className="mt-2 rounded border border-amber-400 bg-white px-3 py-1 hover:bg-amber-100">
                Continue
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

export default function AgentChat({ doc }: { doc: DocumentDetail }) {
  const session = useSession(doc.id)
  const send = useSendMessage(doc.id)
  const approve = useApprove(doc.id)
  const reject = useReject(doc.id)
  const [draft, setDraft] = useState('')
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const end = useRef<HTMLDivElement>(null)

  const busy = send.isPending || approve.isPending || reject.isPending
  const messages = session.data?.messages ?? []
  const pending = session.data?.pending_action ?? null

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' })
  }, [messages.length, send.isPending, pending])

  function ask(text: string, fromBox: boolean) {
    const message = text.trim()
    if (!message || busy) return
    setOutcome(null)
    send.mutate(message, { onSuccess: () => fromBox && setDraft('') }) // on a failure the text stays in the box, so it can be sent again
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    ask(draft, true)
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      ask(draft, true)
    }
  }

  function onApprove(acknowledged: boolean) {
    setOutcome(null)
    approve.mutate(acknowledged, {
      onSuccess: (done) => setOutcome({ tone: 'success', title: done.message }),
      onError: (error) =>
        setOutcome(
          isStaleApproval(error)
            ? {
                tone: 'warning',
                title: 'The document changed after the agent asked to save it, so nothing was saved.',
                text: 'That save request is cancelled. Ask the agent to request it again.',
              }
            : { tone: 'error', title: 'The document was not saved.', text: error.message },
        ),
    })
  }

  function onReject() {
    setOutcome(null)
    reject.mutate(undefined, {
      onSuccess: (done) => setOutcome({ tone: 'info', title: done.message }),
      onError: (error) => setOutcome({ tone: 'error', title: 'Could not reject the request.', text: error.message }),
    })
  }

  const issueCount = doc.issues.length
  const lastIndex = messages.length - 1
  return (
    <div className="space-y-4">
      <section aria-label="Document" className="rounded border border-slate-200 bg-white p-3 text-sm">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-base font-semibold">Document #{doc.id}</span>
          <StatusBadge status={doc.status} />
          <Link to={`/documents/${doc.id}`} className="text-blue-700 underline">
            Open the review page
          </Link>
        </div>
        <p className="mt-1 break-words text-slate-700">
          {doc.data.vendor_name || 'Vendor unknown'} · invoice {doc.data.invoice_number || '?'} · total {formatMoney(doc.data.total, doc.data.currency)} · {issueCount} issue{issueCount === 1 ? '' : 's'}
        </p>
        <p className="break-words text-slate-500">{doc.filename}</p>
        {doc.status === 'confirmed' && <p className="mt-1 text-slate-600">This document is already saved, so the agent can read it but can no longer change it.</p>}
      </section>

      <DuplicatePanel duplicate={doc.duplicate} />

      <section aria-label="Conversation" className="space-y-3">
        {session.isPending && (
          <p role="status" className="text-slate-500">
            Loading the chat…
          </p>
        )}
        {session.isError && (
          <div role="alert" className="rounded border border-red-300 bg-red-50 p-4 text-red-800">
            <p className="font-medium">Could not load the chat.</p>
            <p className="mt-1 text-sm whitespace-pre-line">{session.error.message}</p>
            <button type="button" onClick={() => void session.refetch()} disabled={session.isFetching} className="mt-3 rounded border border-red-300 bg-white px-3 py-1 text-sm hover:bg-red-100 disabled:opacity-50">
              {session.isFetching ? 'Retrying…' : 'Retry'}
            </button>
          </div>
        )}
        {session.data && messages.length === 0 && !send.isPending && <p className="rounded border border-dashed border-slate-300 bg-white p-4 text-center text-slate-600">No messages yet. Ask the agent to review the document, or tell it what to fix.</p>}
        {messages.map((message) => (
          <Message key={message.index} message={message} canContinue={!busy && message.index === messages[lastIndex]?.index} onContinue={() => ask(CONTINUE_PROMPT, false)} />
        ))}
        {send.isPending && (
          <>
            <div className="flex justify-end">
              <div className="min-w-0 max-w-[90%] rounded-lg border border-blue-200 bg-blue-50 p-3">
                <p className="text-xs font-medium text-slate-500">You</p>
                <p className="mt-1 whitespace-pre-wrap break-words">{send.variables}</p>
              </div>
            </div>
            <p role="status" className="flex items-center gap-2 text-slate-600">
              <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-slate-700" />
              The agent is working… it can take several steps, so this may take a little while.
            </p>
          </>
        )}
      </section>

      {send.isError && (
        <div role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-sm text-red-800">
          <p className="font-medium">{sendErrorTitle(send.error)}</p>
          <p className="mt-1 break-words whitespace-pre-line">{send.error.message}</p>
          <p className="mt-1">Your message is still in the box, so you can send it again.</p>
        </div>
      )}

      {outcome && (
        <div role={outcome.tone === 'error' || outcome.tone === 'warning' ? 'alert' : 'status'} className={`rounded border p-3 text-sm ${TONES[outcome.tone]}`}>
          <p className="font-medium break-words">{outcome.title}</p>
          {outcome.text && <p className="mt-1 break-words whitespace-pre-line">{outcome.text}</p>}
        </div>
      )}

      {pending && doc.status === 'draft' && <ApprovalCard pending={pending} doc={doc} changes={changesSinceLastRequest(messages)} busy={busy} onApprove={onApprove} onReject={onReject} />}

      <form onSubmit={onSubmit} className="rounded border border-slate-200 bg-white p-3">
        <label htmlFor="agent-message" className="text-sm font-medium text-slate-700">
          Message to the agent
        </label>
        <textarea
          id="agent-message"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onKeyDown}
          disabled={busy}
          rows={3}
          maxLength={MAX_MESSAGE}
          placeholder="Tell the agent what to do, or answer its questions (e.g. “invoice number is INV-2231”)"
          className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 disabled:bg-slate-100"
        />
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <button type="submit" disabled={busy || draft.trim() === ''} className="rounded bg-slate-900 px-4 py-1.5 text-sm text-white hover:bg-slate-700 disabled:opacity-40">
            {send.isPending ? 'Working…' : 'Send'}
          </button>
          <button type="button" onClick={() => ask(REVIEW_PROMPT, false)} disabled={busy} className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm hover:bg-slate-100 disabled:opacity-40">
            Ask the agent to review it
          </button>
          <span className="text-xs text-slate-500">Enter sends, Shift+Enter adds a line.</span>
        </div>
      </form>
      <div ref={end} />
    </div>
  )
}
