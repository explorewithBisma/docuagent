/** The agent API: POST /agent/chat, GET /agent/sessions/{id}, POST /agent/sessions/{id}/approve|reject (the same endpoints the Streamlit Agent page uses). */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, apiGet, apiPost } from './client'
import { documentKey } from './documents'
import type { components } from './schema'

export type ChatMessage = components['schemas']['ChatMessageOut']
export type ChatReply = components['schemas']['ChatResponse']
export type AgentSession = components['schemas']['SessionOut']
export type PendingAction = components['schemas']['PendingAction']
export type ToolStep = components['schemas']['ToolTraceEntry']
export type FieldChange = components['schemas']['FieldChange']

/** One chat per document, with a name that never changes, so the history survives a reload and the backend's "switched document" rule (which wipes a
 *  session's history) never fires. When sign-in exists this id MUST include the user (e.g. `user-<id>-doc-<id>`), or two users would share one chat. */
export const sessionIdFor = (documentId: number): string => `doc-${documentId}`

export const sessionKey = (documentId: number) => ['agent-session', documentId] as const

const EMPTY_SESSION = (documentId: number): AgentSession => ({ session_id: sessionIdFor(documentId), document_id: documentId, messages: [], pending_action: null })

/** The stored chat of a document. A document nobody has talked about yet has no session (404): that is an empty chat, not an error. */
export function useSession(documentId: number) {
  return useQuery({
    queryKey: sessionKey(documentId),
    queryFn: async ({ signal }) => {
      try {
        return await apiGet('/agent/sessions/{session_id}', { params: { session_id: sessionIdFor(documentId) }, signal })
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return EMPTY_SESSION(documentId)
        throw error
      }
    },
  })
}

/** After anything the agent may have done: read the chat, the document and the list again, so every page agrees. */
function useRefreshEverything(documentId: number) {
  const queryClient = useQueryClient()
  // returned to the mutation, so it counts as "still working" until the chat has been re-read (no flicker where the new message is missing)
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: sessionKey(documentId) }),
      queryClient.invalidateQueries({ queryKey: documentKey(documentId) }),
      queryClient.invalidateQueries({ queryKey: ['documents'] }),
    ])
}

/** Send one message. It runs the agent (up to 6 tool calls), so it can take many seconds. A failed turn can still have changed the document, so
 *  everything is re-read whether it worked or not. Never retried automatically: every call spends AI quota. */
export function useSendMessage(documentId: number) {
  const refresh = useRefreshEverything(documentId)
  return useMutation({
    mutationFn: (message: string) => apiPost('/agent/chat', { body: { session_id: sessionIdFor(documentId), message, document_id: documentId } }),
    onSettled: refresh,
  })
}

/** True for the backend's "the document changed after the save was requested" refusal (409 with `stale: true`). */
export function isStaleApproval(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && typeof error.detail === 'object' && error.detail !== null && (error.detail as { stale?: unknown }).stale === true
}

/** The user clicked Approve & Save. Only a click calls this; it is never retried. */
export function useApprove(documentId: number) {
  const queryClient = useQueryClient()
  const refresh = useRefreshEverything(documentId)
  return useMutation({
    mutationFn: (acknowledged: boolean) =>
      apiPost('/agent/sessions/{session_id}/approve', { params: { session_id: sessionIdFor(documentId) }, body: { acknowledge_instruction_warning: acknowledged } }),
    onSuccess: ({ document }) => queryClient.setQueryData(documentKey(documentId), document),
    onSettled: refresh, // a refusal also changes things on the server (the request is cleared and a note is added)
  })
}

export function useReject(documentId: number) {
  const refresh = useRefreshEverything(documentId)
  return useMutation({
    mutationFn: () => apiPost('/agent/sessions/{session_id}/reject', { params: { session_id: sessionIdFor(documentId) } }),
    onSettled: refresh,
  })
}
