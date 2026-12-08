import type { FieldChange } from '../../api/agent'
import { fieldLabel } from '../../lib/documentForm'

const EMPTY = '(empty)'

/** Field changes as "Label: old → new". Plain text only: the values come from documents and from the user's own messages. */
export default function ChangeList({ changes }: { changes: FieldChange[] }) {
  return (
    <ul className="space-y-1 text-sm">
      {changes.map((change) => (
        <li key={change.field} className="break-words">
          <span className="font-medium">{fieldLabel(change.field)}:</span>{' '}
          <span className={change.old ? 'text-slate-600 line-through' : 'text-slate-500 italic'}>{change.old ?? EMPTY}</span>
          <span aria-label="changed to"> → </span>
          <span className={change.new ? 'font-medium text-slate-900' : 'text-slate-500 italic'}>{change.new ?? EMPTY}</span>
        </li>
      ))}
    </ul>
  )
}
