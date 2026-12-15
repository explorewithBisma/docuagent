import { useState } from 'react'
import type { FieldChange, PendingAction } from '../../api/agent'
import type { DocumentDetail } from '../../api/documents'
import { IssuesPanel } from '../document/DocumentPanels'
import DocumentReadOnly from '../document/DocumentReadOnly'
import InstructionCheck from '../document/InstructionCheck'
import { instructionWarnings } from '../../lib/instructionWarning'
import ChangeList from './ChangeList'

interface Props {
  pending: PendingAction
  doc: DocumentDetail
  changes: FieldChange[]
  busy: boolean
  onApprove: (acknowledged: boolean) => void
  onReject: () => void
}

/** The agent asked to save the document. Nothing is saved until the user clicks Approve & Save here: the agent has no way to do it. */
export default function ApprovalCard({ pending, doc, changes, busy, onApprove, onReject }: Props) {
  const errors = doc.issues.filter((issue) => issue.severity === 'error').length
  const flagged = instructionWarnings(doc.issues)
  const request = `${pending.requested_at}|${JSON.stringify(doc.data)}` // a new request or a changed value unticks the box
  const [checkedRequest, setCheckedRequest] = useState<string | null>(null)
  const acknowledged = flagged.length > 0 && checkedRequest === request
  return (
    <section aria-label="Save request" className="rounded border-2 border-amber-400 bg-amber-50 p-4">
      <h2 className="text-lg font-semibold text-amber-900">The agent asks you to save document #{pending.document_id}</h2>
      <p className="mt-1 text-sm text-amber-900">Nothing is saved until you approve.</p>

      {(pending.save_anyway || errors > 0) && (
        <p role="alert" className="mt-3 rounded border border-red-300 bg-red-50 p-2 text-sm text-red-800">
          This will save the document even though it still has {errors} error{errors === 1 ? '' : 's'}.
        </p>
      )}

      <div className="mt-4">
        <h3 className="text-sm font-semibold text-slate-800">What the agent changed</h3>
        {changes.length > 0 ? (
          <div className="mt-1 rounded border border-slate-200 bg-white p-3">
            <ChangeList changes={changes} />
          </div>
        ) : (
          <p className="mt-1 text-sm text-slate-600">The agent changed no fields for this request. (Edits you made on the review page are not listed here, but they are in the values below.)</p>
        )}
      </div>

      <div className="mt-4">
        <h3 className="text-sm font-semibold text-slate-800">The values that will be saved</h3>
        <div className="mt-1 rounded border border-slate-200 bg-white p-3">
          <DocumentReadOnly data={doc.data} />
        </div>
      </div>

      <div className="mt-4">
        <h3 className="mb-1 text-sm font-semibold text-slate-800">Remaining problems</h3>
        <IssuesPanel issues={doc.issues} stale={false} />
      </div>

      {flagged.length > 0 && (
        <div className="mt-4">
          <InstructionCheck documentId={doc.id} warnings={flagged} checked={acknowledged} onChange={(checked) => setCheckedRequest(checked ? request : null)} />
        </div>
      )}

      <div className="mt-4 flex flex-wrap gap-3">
        <button type="button" onClick={() => onApprove(acknowledged)} disabled={busy || (flagged.length > 0 && !acknowledged)} className="rounded bg-green-700 px-4 py-1.5 text-sm text-white hover:bg-green-800 disabled:opacity-50">
          Approve &amp; Save
        </button>
        <button type="button" onClick={onReject} disabled={busy} className="rounded border border-slate-300 bg-white px-4 py-1.5 text-sm hover:bg-slate-100 disabled:opacity-50">
          Reject
        </button>
      </div>
    </section>
  )
}
