export function docsListPath(teamId: string, caseId?: string) {
  if (!caseId) return `/teams/${teamId}/docs`
  const query = new URLSearchParams({ case_id: caseId })
  return `/teams/${teamId}/docs?${query.toString()}`
}

export function docsUploadPath(teamId: string, caseId?: string) {
  const query = new URLSearchParams({ tab: 'upload' })
  if (caseId) query.set('case_id', caseId)
  return `/teams/${teamId}/docs?${query.toString()}`
}
