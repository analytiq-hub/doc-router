/** A price per token (LiteLLM's table) as dollars per million tokens; "—" when it is not known. */
export function perMillion(costPerToken: number | null | undefined): string {
  if (!costPerToken) return '—'
  const dollars = costPerToken * 1_000_000
  return `$${dollars.toFixed(dollars < 0.1 ? 3 : 2)}`
}
