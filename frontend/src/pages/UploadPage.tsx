import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { Link, useNavigate } from 'react-router'
import { ApiError } from '../api/client'
import { useUploadDocument, type UploadResult } from '../api/documents'
import StatusBadge from '../components/StatusBadge'
import { ACCEPT, MAX_PDF_PAGES, MAX_UPLOAD_MB, checkFile, describeType, formatSize } from '../lib/uploadCheck'

/** A heading for what the backend refused, by HTTP status (the backend's own message follows it). null = the message says it all. */
function errorTitle(status: number): string | null {
  if (status === 0) return null // "Could not reach the backend at ... Is it running? (uvicorn ...)" is already complete
  if (status === 400) return 'The file could not be used.'
  if (status === 413) return 'The file is too large.'
  if (status === 415) return 'This file type is not supported.'
  if (status === 422) return 'This document cannot be read.' // too many pages, damaged or password-protected PDF, or too long for the free AI tier
  if (status === 502 || status === 503) return 'The AI could not read the document right now.'
  return 'The upload failed.'
}

/** Worth trying again with the same file: the backend was unreachable or failed. A 4xx means the FILE is the problem, so retrying cannot help. */
const isRetryable = (status: number) => status === 0 || status >= 500

function Spinner() {
  return <span aria-hidden="true" className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-slate-700" />
}

const SECONDARY = 'rounded border border-slate-300 bg-white px-3 py-1.5 text-sm hover:bg-slate-100 disabled:opacity-40'

function AlreadyUploaded({ result }: { result: UploadResult }) {
  const { document } = result
  return (
    <div role="status" className="mt-4 rounded border border-blue-300 bg-blue-50 p-4 text-sm text-blue-900">
      <p className="font-medium">This file was already uploaded.</p>
      <p className="mt-1">
        It is document #{document.id} <StatusBadge status={document.status} /> ({document.filename}). Nothing new was read.
      </p>
      <Link to={`/documents/${document.id}`} className="mt-2 inline-block font-medium underline">
        Open document #{document.id}
      </Link>
    </div>
  )
}

export default function UploadPage() {
  const navigate = useNavigate()
  const upload = useUploadDocument()
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [selected, setSelected] = useState<File | null>(null) // a file that passed the browser-side check and is waiting for the Upload button
  const [rejection, setRejection] = useState<string | null>(null) // the browser-side check said no: no file is selected, nothing is sent
  const [existing, setExisting] = useState<UploadResult | null>(null) // the backend recognised the same file
  const busy = upload.isPending

  function openPicker() {
    inputRef.current?.click()
  }

  /** Pressing Upload: the only place a file is sent. */
  function start(file: File) {
    setRejection(null)
    setExisting(null)
    upload.mutate(file, {
      onSuccess: (result) => {
        if (result.file_duplicate) {
          setExisting(result)
          setSelected(null) // this file is dealt with: it already has a document
        } else navigate(`/documents/${result.document.id}`)
      },
    })
  }

  function reject(message: string) {
    setSelected(null) // the latest choice wins: a refused file replaces the earlier selection
    setRejection(message)
  }

  /** Back to the start: nothing selected, no message, no error. */
  function remove() {
    upload.reset()
    setSelected(null)
    setRejection(null)
    setExisting(null)
  }

  /** A file was chosen or dropped. It is only CHECKED and selected here; nothing is sent until Upload is pressed. */
  function choose(files: FileList | null) {
    if (busy) return
    const list = Array.from(files ?? []) // copied now: the input's FileList is emptied when the input is reset
    if (list.length === 0) return
    upload.reset() // forget the previous error
    setExisting(null)
    const file = list[0]
    if (list.length > 1 || !file) return reject('Please choose one file at a time.')
    const problem = checkFile(file)
    if (problem) return reject(problem)
    setRejection(null)
    setSelected(file)
  }

  function onPick(event: ChangeEvent<HTMLInputElement>) {
    choose(event.target.files)
    event.target.value = '' // so choosing the same file again (after Remove, or after fixing a problem) still counts as a change
  }
  function onDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault() // this is what allows a drop
    if (!busy) setDragging(true)
  }
  function onDragLeave(event: DragEvent<HTMLDivElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false) // not when moving onto a child element
  }
  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragging(false)
    choose(event.dataTransfer.files)
  }

  const failure = upload.isError ? upload.error : null
  const status = failure instanceof ApiError ? failure.status : -1
  const title = failure ? errorTitle(status) : null

  return (
    <section>
      <h1 className="text-2xl font-semibold">Upload</h1>
      <p className="mt-1 text-slate-600">
        Choose or drop an invoice or receipt, then press Upload. The AI reads it and creates a draft for you to review. Nothing is saved until you confirm it.
      </p>

      <div
        role="group"
        aria-label="Upload area"
        onDragOver={onDragOver}
        onDragEnter={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className={`mt-6 rounded-lg border-2 border-dashed p-10 text-center transition-colors ${
          dragging ? 'border-blue-500 bg-blue-50' : 'border-slate-300 bg-white'
        } ${busy ? 'opacity-90' : ''}`}
      >
        {selected ? (
          <div role="group" aria-label="Selected file" className="mx-auto max-w-md rounded border border-slate-200 bg-slate-50 p-4 text-left">
            <p className="font-medium break-all text-slate-900">{selected.name}</p>
            <p className="mt-0.5 text-sm text-slate-600">
              {formatSize(selected.size)} · {describeType(selected)}
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              {/* after a failure the way forward is "Try again" (below) or another file, so Upload is offered only while nothing has failed */}
              {!failure && (
                <button type="button" onClick={() => start(selected)} disabled={busy} className="rounded bg-slate-900 px-4 py-1.5 text-sm text-white hover:bg-slate-700 disabled:opacity-40">
                  {busy ? 'Uploading…' : 'Upload'}
                </button>
              )}
              <button type="button" onClick={openPicker} disabled={busy} className={SECONDARY}>
                Choose another
              </button>
              <button type="button" onClick={remove} disabled={busy} className={SECONDARY}>
                Remove
              </button>
            </div>
          </div>
        ) : (
          <>
            <p className="text-slate-700">{dragging ? 'Drop the file to select it' : 'Drag and drop an invoice or receipt here'}</p>
            <p className="my-2 text-sm text-slate-400">or</p>
            <button type="button" onClick={openPicker} className="rounded bg-slate-900 px-4 py-1.5 text-sm text-white hover:bg-slate-700">
              Choose file
            </button>
          </>
        )}

        {busy && (
          <div role="status" className="mt-4 flex flex-col items-center gap-2 text-slate-700">
            <Spinner />
            <p className="font-medium">Reading {selected?.name ?? 'the file'}…</p>
            <p className="text-sm text-slate-500">The AI is extracting the data. This usually takes a few seconds, and longer when the service is busy.</p>
          </div>
        )}

        <input ref={inputRef} type="file" accept={ACCEPT} onChange={onPick} disabled={busy} tabIndex={-1} aria-label="Choose an invoice or receipt file" className="sr-only" />
        <p className="mt-4 text-xs text-slate-500">
          PDF, PNG or JPG · up to {MAX_UPLOAD_MB} MB · PDFs up to {MAX_PDF_PAGES} pages
        </p>
      </div>

      {rejection && (
        <p role="alert" className="mt-4 rounded border border-red-300 bg-red-50 p-3 text-sm text-red-800">
          {rejection}
        </p>
      )}

      {failure && (
        <div role="alert" className="mt-4 rounded border border-red-300 bg-red-50 p-4 text-sm text-red-800">
          {title && <p className="font-medium">{title}</p>}
          <p className={`${title ? 'mt-1 ' : ''}whitespace-pre-line`}>{failure.message}</p>
          {isRetryable(status) && selected && (
            <button type="button" onClick={() => start(selected)} className="mt-3 rounded border border-red-300 bg-white px-3 py-1 hover:bg-red-100">
              Try again
            </button>
          )}
        </div>
      )}

      {existing && <AlreadyUploaded result={existing} />}
    </section>
  )
}
