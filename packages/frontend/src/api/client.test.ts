/**
 * Tests for API client.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { apiFetch, apiFetchBlob, ApiError } from './client'
import { useAuthStore } from '@/stores/authStore'
import type { User } from '@/types/user'

const mockUser: User = {
    id: '1',
    email: 'test@example.com',
    storage_provider: 'github',
    role: 'user',
    tier: 'free',
}

// Mock fetch
const mockFetch = vi.fn<typeof global.fetch>()
global.fetch = mockFetch

// Mock window.location
const mockLocation = { href: '' }
Object.defineProperty(window, 'location', {
  value: mockLocation,
  writable: true,
})

describe('apiFetch', () => {
  beforeEach(() => {
    // Reset auth store before each test
    useAuthStore.getState().logout()
    mockFetch.mockClear()
    mockLocation.href = ''
  })

  describe('authorization header injection', () => {
    it('includes authorization header when token exists', async () => {
      useAuthStore.getState().setAuth(
        mockUser,
        'test-token',
        'refresh-token'
      )

      mockFetch.mockResolvedValueOnce({
        ok: true,
        json: async () => ({ data: 'test' }),
        status: 200,
      } as unknown as Response)

      await apiFetch('/test', { method: 'GET' })

      expect(mockFetch).toHaveBeenCalledWith(
        expect.any(String),
        expect.objectContaining({
          headers: expect.objectContaining({
            Authorization: 'Bearer test-token',
          }),
        })
      )
    })

    it('does not include authorization header when authRequired is false', async () => {
      useAuthStore.getState().setAuth(
        mockUser,
        'test-token',
        'refresh-token'
      )

      mockFetch.mockResolvedValueOnce({
        ok: true,
        json: async () => ({ data: 'test' }),
        status: 200,
      } as unknown as Response)

      await apiFetch('/test', { authRequired: false })

      expect(mockFetch).toHaveBeenCalledWith(
        expect.any(String),
        expect.objectContaining({
          headers: expect.not.objectContaining({
            Authorization: expect.any(String),
          }),
        })
      )
    })
  })

  describe('401 retry with token refresh', () => {
    it('retries with new token on 401', async () => {
      // Set up initial auth state
      useAuthStore.getState().setAuth(
        mockUser,
        'expired-token',
        'valid-refresh-token'
      )

      // First call returns 401, second succeeds
      mockFetch
        .mockResolvedValueOnce({
          ok: false,
          status: 401,
          json: async () => ({ detail: 'Unauthorized' }),
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          json: async () => ({ access_token: 'new-token', refresh_token: 'new-refresh' }),
          status: 200,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          json: async () => ({ data: 'success' }),
          status: 200,
        } as unknown as Response)

      const result = await apiFetch('/test')

      expect(mockFetch).toHaveBeenCalledTimes(3) // Initial, refresh, retry
      expect(result).toEqual({ data: 'success' })
      expect(useAuthStore.getState().accessToken).toBe('new-token')
    })

    it('only retries once to prevent infinite loops', async () => {
      useAuthStore.getState().setAuth(
        mockUser,
        'expired-token',
        'valid-refresh-token'
      )

      // Both calls return 401
      mockFetch
        .mockResolvedValueOnce({
          ok: false,
          status: 401,
          json: async () => ({ detail: 'Unauthorized' }),
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          json: async () => ({ access_token: 'new-token' }),
          status: 200,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: false,
          status: 401,
          json: async () => ({ detail: 'Unauthorized' }),
        } as unknown as Response)

      await expect(apiFetch('/test')).rejects.toThrow(ApiError)
      expect(mockFetch).toHaveBeenCalledTimes(3) // Should not retry again
    })

    it('logs out and redirects on failed refresh', async () => {
      useAuthStore.getState().setAuth(
        mockUser,
        'expired-token',
        'invalid-refresh-token'
      )

      mockFetch
        .mockResolvedValueOnce({
          ok: false,
          status: 401,
          json: async () => ({ detail: 'Unauthorized' }),
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: false,
          status: 401,
          json: async () => ({ detail: 'Invalid refresh token' }),
        } as unknown as Response)

      await expect(apiFetch('/test')).rejects.toThrow(ApiError)
      expect(useAuthStore.getState().accessToken).toBeNull()
      expect(mockLocation.href).toContain('/login')
    })
  })

  describe('error handling', () => {
    it('throws ApiError with correct status and detail', async () => {
      // Mock Response object with all required properties
      const errorResponse = {
        ok: false,
        status: 404,
        statusText: 'Not Found',
        json: async () => ({ detail: 'Not found', code: 'not_found' }),
        headers: new Headers({ 'Content-Type': 'application/json' }),
      } as Response
      mockFetch.mockResolvedValueOnce(errorResponse)

      let caughtError: unknown = null
      try {
        await apiFetch('/test')
      } catch (e) {
        caughtError = e
      }

      expect(caughtError).toBeInstanceOf(ApiError)
      if (caughtError instanceof ApiError) {
        expect(caughtError.status).toBe(404)
        expect(caughtError.code).toBe('not_found')
        expect(caughtError.message).toBe('Not found')
      }
    })

    it('names the field in a Pydantic validation error', async () => {
      // FastAPI answers a 422 with a *list* of error objects, and
      // `new Error(list)` stringifies to "[object Object]" — which is what
      // screens were showing, stamped under whichever field they blame.
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 422,
        json: async () => ({
          detail: [
            {
              type: 'string_too_long',
              loc: ['body', 'affiliation'],
              msg: 'String should have at most 200 characters',
            },
          ],
        }),
      } as unknown as Response)

      let caughtError: unknown = null
      try {
        await apiFetch('/test')
      } catch (e) {
        caughtError = e
      }

      expect(caughtError).toBeInstanceOf(ApiError)
      expect((caughtError as ApiError).message).toBe(
        'affiliation: String should have at most 200 characters',
      )
    })

    it('falls back to the message alone when the error names no field', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 422,
        json: async () => ({ detail: [{ loc: ['body'], msg: 'Input is invalid' }] }),
      } as unknown as Response)

      await expect(apiFetch('/test')).rejects.toThrow('Input is invalid')
    })

    it('handles non-JSON error responses', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 500,
        json: async () => {
          throw new Error('Invalid JSON')
        },
      } as unknown as Response)

      await expect(apiFetch('/test')).rejects.toThrow(ApiError)
    })

    it('returns undefined for 204 No Content', async () => {
      mockFetch.mockResolvedValueOnce({
        ok: true,
        status: 204,
      } as unknown as Response)

      const result = await apiFetch('/test')
      expect(result).toBeUndefined()
    })
  })
})

describe('apiFetchBlob', () => {
  beforeEach(() => {
    useAuthStore.getState().logout()
    mockFetch.mockClear()
    mockLocation.href = ''
  })

  it('returns blob data', async () => {
    useAuthStore.getState().setAuth(
      mockUser,
      'test-token',
      'refresh-token'
    )

    const mockBlob = new Blob(['test content'], { type: 'application/pdf' })
    mockFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      blob: async () => mockBlob,
    } as unknown as Response)

    const result = await apiFetchBlob('/test.pdf')
    expect(result).toBe(mockBlob)
  })

  it('handles 401 with token refresh', async () => {
    useAuthStore.getState().setAuth(
      mockUser,
      'expired-token',
      'valid-refresh-token'
    )

    const mockBlob = new Blob(['content'])
    mockFetch
      .mockResolvedValueOnce({
        ok: false,
        status: 401,
      } as unknown as Response)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ access_token: 'new-token' }),
        status: 200,
      } as unknown as Response)
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        blob: async () => mockBlob,
      } as unknown as Response)

    const result = await apiFetchBlob('/test.pdf')
    expect(result).toBe(mockBlob)
  })
})
