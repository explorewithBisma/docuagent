import type { ToolStep } from '../../api/agent'
import ChangeList from './ChangeList'

/** `source_message` is typed as a loose object by the schema: read just the two things we show. */
function sourceOf(step: ToolStep): { index: number; text: string } | null {
  const source = step.source_message
  if (!source || typeof source.index !== 'number' || typeof source.text !== 'string') return null
  return { index: source.index, text: source.text }
}

/** What the agent did for one answer, collapsed by default so the chat stays readable. */
export default function ToolSteps({ steps }: { steps: ToolStep[] }) {
  if (steps.length === 0) return null
  return (
    <details className="mt-2 text-sm">
      <summary className="cursor-pointer text-slate-600">
        What the agent did ({steps.length} step{steps.length === 1 ? '' : 's'})
      </summary>
      <ol className="mt-2 space-y-2">
        {steps.map((step) => {
          const source = sourceOf(step)
          return (
            <li key={step.step} className="break-words">
              <span aria-label={step.ok ? 'worked' : 'failed'} className={step.ok ? 'text-green-700' : 'text-red-700'}>
                {step.ok ? '✓' : '✗'}
              </span>{' '}
              <span className="font-medium">
                {step.step}. {step.tool}
              </span>
              {step.summary ? ` – ${step.summary}` : ''}
              {source && (
                <p className="ml-4 text-slate-500">
                  ↳ from your message #{source.index}: “{source.text}”
                </p>
              )}
              {(step.changes ?? []).length > 0 && (
                <div className="mt-1 ml-4">
                  <ChangeList changes={step.changes ?? []} />
                </div>
              )}
            </li>
          )
        })}
      </ol>
    </details>
  )
}
