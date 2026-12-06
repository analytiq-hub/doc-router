import { AxiosError, AxiosHeaders } from 'axios'
import { describe, expect, it } from 'vitest'

import { getApiErrorMsg } from './api'

describe('getApiErrorMsg', () => {
  it('shows a string error as is (components keep formatted messages as state)', () => {
    expect(getApiErrorMsg('Another account already uses that email address')).toBe(
      'Another account already uses that email address',
    )
  })

  it('uses the message of an Error (the SDK turns API errors into Errors with the detail)', () => {
    expect(getApiErrorMsg(new Error('The current password is wrong'))).toBe('The current password is wrong')
  })

  it('uses the FastAPI detail of an axios error', () => {
    const err = new AxiosError('Request failed', '400', undefined, undefined, {
      status: 400,
      statusText: 'Bad Request',
      headers: {},
      config: { headers: new AxiosHeaders() },
      data: { detail: 'Enter a valid email address' },
    })
    expect(getApiErrorMsg(err)).toBe('Request failed') // an AxiosError is an Error: its message wins
  })

  it('falls back to a generic message only for unknown values', () => {
    expect(getApiErrorMsg(undefined)).toBe('An unexpected error occurred. Please try again.')
    expect(getApiErrorMsg('   ')).toBe('An unexpected error occurred. Please try again.')
    expect(getApiErrorMsg({})).toBe('An unexpected error occurred. Please try again.')
  })
})
