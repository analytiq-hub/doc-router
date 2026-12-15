import { describe, expect, it } from 'vitest';
import { perMillion } from '@/lib/llmCost';

describe('perMillion', () => {
  it('shows a price per token as dollars per million tokens', () => {
    expect(perMillion(3e-6)).toBe('$3.00');
    expect(perMillion(1.5e-7)).toBe('$0.15');
    expect(perMillion(2e-8)).toBe('$0.020'); // small prices keep a third digit
  });

  it('shows a dash when the price is not known', () => {
    expect(perMillion(0)).toBe('—');
    expect(perMillion(undefined)).toBe('—');
    expect(perMillion(null)).toBe('—');
  });
});
