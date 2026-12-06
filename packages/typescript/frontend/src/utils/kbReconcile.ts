import type { ReconcileKnowledgeBaseResponse } from '@docrouter/sdk'

/** Toast text for a knowledge base reconciliation, including restored search indexes. */
export function reconcileSummary(result: ReconcileKnowledgeBaseResponse): string {
  const counts =
    `${result.missing_documents.length} missing, ${result.stale_documents.length} stale, ` +
    `${result.orphaned_vectors} orphaned vectors`
  if (result.search_indexes === 'created') return `Search indexes restored. ${counts}`
  if (result.search_indexes === 'missing') return `Search indexes missing. ${counts}`
  if (result.search_indexes === 'error') return `Search indexes could not be checked. ${counts}`
  return `Reconciliation complete: ${counts}`
}
