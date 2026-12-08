/** Which fields the agent changed for the current save request, read from the stored tool trace (so it survives a reload). No business logic: it only
 *  folds the backend's own old -> new records. */

import type { ChatMessage, FieldChange } from '../api/agent'

/** The changes made after the PREVIOUS approval request (or from the start) up to now: per field, the first old value and the last new value.
 *  A field the agent changed and then changed back is not listed. Messages with no trace are fine. */
export function changesSinceLastRequest(messages: ChatMessage[]): FieldChange[] {
  const steps = messages.flatMap((message) => message.tool_trace ?? [])
  const requests = steps.flatMap((step, index) => (step.tool === 'request_confirmation' && step.ok ? [index] : []))
  const start = (requests.at(-2) ?? -1) + 1 // the current request is the last one; what it covers starts after the one before it

  const folded = new Map<string, FieldChange>()
  for (const step of steps.slice(start)) {
    for (const change of step.changes ?? []) {
      const seen = folded.get(change.field)
      folded.set(change.field, { field: change.field, old: seen ? seen.old : change.old, new: change.new })
    }
  }
  return [...folded.values()].filter((change) => (change.old ?? null) !== (change.new ?? null))
}
