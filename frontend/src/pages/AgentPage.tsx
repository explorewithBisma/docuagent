import { Link, useSearchParams } from 'react-router'
import { ApiError } from '../api/client'
import { useDocument, useDocuments, type DocumentSummary } from '../api/documents'
import AgentChat from '../components/agent/AgentChat'

/** "#5 · Blue Harbor · INV-77": plain text, the vendor comes from a document. */
function optionLabel(doc: DocumentSummary): string {
  return `#${doc.id} · ${doc.vendor_name || 'vendor unknown'} · ${doc.invoice_number || 'no invoice number'}`
}

export default function AgentPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const raw = searchParams.get('document') // the URL holds the chat's document, so a reload or a shared link opens the same chat
  const id = raw !== null && /^\d+$/.test(raw) ? Number(raw) : undefined
  const documents = useDocuments(undefined)
  const document = useDocument(id)

  const all = documents.data ?? []
  const drafts = all.filter((doc) => doc.status === 'draft') // drafts first: they are the ones that still need the agent
  const confirmed = all.filter((doc) => doc.status === 'confirmed')
  const listed = id !== undefined && all.some((doc) => doc.id === id)

  let body
  if (raw === null || raw === '') {
    body = (
      <p className="rounded border border-dashed border-slate-300 bg-white p-8 text-center text-slate-600">
        {documents.data && all.length === 0 ? (
          <>
            There are no documents yet.{' '}
            <Link to="/upload" className="text-blue-700 underline">
              Upload one
            </Link>{' '}
            to chat about it.
          </>
        ) : (
          'Choose a document above to chat with the agent about it.'
        )}
      </p>
    )
  } else if (id === undefined) {
    body = (
      <div role="alert" className="rounded border border-slate-300 bg-white p-6 text-center">
        <p className="font-semibold">Document not found</p>
        <p className="mt-1 text-slate-600">"{raw}" is not a document number.</p>
      </div>
    )
  } else if (document.isPending) {
    body = (
      <p role="status" className="text-slate-500">
        Loading document #{id}…
      </p>
    )
  } else if (document.isError) {
    body =
      document.error instanceof ApiError && document.error.status === 404 ? (
        <div role="alert" className="rounded border border-slate-300 bg-white p-6 text-center">
          <p className="font-semibold">Document not found</p>
          <p className="mt-1 text-slate-600">There is no document #{id}. It may have been deleted, or the number is wrong.</p>
        </div>
      ) : (
        <div role="alert" className="rounded border border-red-300 bg-red-50 p-4 text-red-800">
          <p className="font-medium">Could not load document #{id}.</p>
          <p className="mt-1 text-sm whitespace-pre-line">{document.error.message}</p>
          <button type="button" onClick={() => void document.refetch()} disabled={document.isFetching} className="mt-3 rounded border border-red-300 bg-white px-3 py-1 text-sm hover:bg-red-100 disabled:opacity-50">
            {document.isFetching ? 'Retrying…' : 'Retry'}
          </button>
        </div>
      )
  } else {
    body = <AgentChat key={document.data.id} doc={document.data} />
  }

  return (
    <section>
      <h1 className="text-2xl font-semibold">Agent</h1>
      <p className="mt-1 text-sm text-slate-600">Chat about one document. The agent checks it and asks you for anything missing. It can only ask to save it: you approve.</p>

      <div className="mt-4">
        <label htmlFor="agent-document" className="text-sm text-slate-600">
          Document
        </label>
        <select
          id="agent-document"
          value={raw ?? ''}
          onChange={(event) => setSearchParams(event.target.value ? { document: event.target.value } : {})}
          className="mt-1 block w-full rounded border border-slate-300 bg-white px-2 py-1 text-slate-900"
        >
          <option value="">{documents.isPending ? 'Loading documents…' : 'Choose a document…'}</option>
          {id !== undefined && !listed && <option value={String(id)}>Document #{id}</option>}
          {drafts.length > 0 && (
            <optgroup label="Drafts (not saved yet)">
              {drafts.map((doc) => (
                <option key={doc.id} value={doc.id}>
                  {optionLabel(doc)}
                </option>
              ))}
            </optgroup>
          )}
          {confirmed.length > 0 && (
            <optgroup label="Confirmed">
              {confirmed.map((doc) => (
                <option key={doc.id} value={doc.id}>
                  {optionLabel(doc)}
                </option>
              ))}
            </optgroup>
          )}
        </select>
        {documents.isError && (
          <p role="alert" className="mt-2 text-sm whitespace-pre-line text-red-700">
            Could not load the document list. {documents.error.message}
          </p>
        )}
      </div>

      <div className="mt-6">{body}</div>
    </section>
  )
}
