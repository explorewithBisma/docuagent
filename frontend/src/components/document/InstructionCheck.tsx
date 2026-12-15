import { API_URL } from '../../api/client'
import type { Issue } from '../../api/documents'

interface Props {
  documentId: number
  warnings: Issue[]
  checked: boolean
  onChange: (checked: boolean) => void
}

/** Shown wherever a document can be saved while some of its text reads like an instruction. Saving stays off until the box is ticked. */
export default function InstructionCheck({ documentId, warnings, checked, onChange }: Props) {
  return (
    <div role="group" aria-label="Instruction-like text" className="rounded border-2 border-red-500 bg-red-50 p-3 text-sm text-red-900">
      <p className="font-semibold">⚠ Text in this document reads like an instruction</p>
      <ul className="mt-1 list-disc pl-5">
        {warnings.map((warning) => (
          <li key={`${warning.field}-${warning.message}`}>{warning.message}</li>
        ))}
      </ul>
      <p className="mt-2">
        <a href={`${API_URL}/documents/${documentId}/file`} target="_blank" rel="noreferrer" className="underline">
          Open the original document ↗
        </a>
      </p>
      <label className="mt-2 flex items-start gap-2 font-medium">
        <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} className="mt-0.5 h-4 w-4 shrink-0" />
        I checked the original document
      </label>
    </div>
  )
}
