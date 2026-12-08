import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  api,
  ApiError,
  getActiveCommunityId,
  getStoredToken,
  parseSteamInput,
  setActiveCommunityId,
  setStoredToken,
} from '../api';

describe('parseSteamInput', () => {
  it('parses valid SteamID64 values', () => {
    const res = parseSteamInput('  76561198012345678  ');
    expect(res).toEqual({
      trimmed: '76561198012345678',
      steamId64: '76561198012345678',
      profileUrl: null,
    });
  });

  it('recognizes supported CS2 / Steam profile URLs', () => {
    const res = parseSteamInput('https://steamcommunity.com/id/kairo');
    expect(res.steamId64).toBeNull();
    expect(res.profileUrl).toBe('https://steamcommunity.com/id/kairo');
  });

  it('keeps plain nicknames unlinked', () => {
    const res = parseSteamInput('Kairo');
    expect(res).toEqual({ trimmed: 'Kairo', steamId64: null, profileUrl: null });
  });
});

describe('api client auth & CSRF behavior', () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    localStorage.clear();
    document.cookie = 'stackforge_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/';
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it('uses the HttpOnly cookie session (no Bearer token) and attaches X-CSRF-Token on mutations', async () => {
    localStorage.setItem('stackforge_session_token', 'legacy-tok');
    setStoredToken('tok-123');
    expect(getStoredToken()).toBeNull();
    expect(localStorage.getItem('stackforge_session_token')).toBeNull();
    document.cookie = 'stackforge_csrf=csrf-abc-999; path=/';

    const calls: Array<{ url: string; method?: string; headers: Record<string, string> }> = [];
    globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      calls.push({
        url: String(url),
        method: init?.method,
        headers: (init?.headers as Record<string, string>) || {},
      });
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    await api.listPlayers();
    expect(calls[0].headers['Authorization']).toBeUndefined();
    expect(calls[0].headers['X-CSRF-Token']).toBeUndefined();

    await api.createRoom('Night Stack');
    expect(calls[1].method).toBe('POST');
    expect(calls[1].headers['X-CSRF-Token']).toBe('csrf-abc-999');

    setActiveCommunityId('comm-42');
    expect(getActiveCommunityId()).toBe('comm-42');
    await api.updatePlayerAvailability('cp-1', 'IN_QUEUE', 'Ready');
    expect(calls[2].headers['X-Community-Id']).toBe('comm-42');
    expect(calls[2].headers['X-CSRF-Token']).toBe('csrf-abc-999');
  });

  it('raises structured ApiError with status, code, and reasons', async () => {
    globalThis.fetch = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          detail: {
            message: 'Constraints cannot be satisfied.',
            code: 'UNSATISFIABLE_CONSTRAINTS',
            reasons: ['Player locked to Team A and Team B'],
          },
        }),
        { status: 422, headers: { 'Content-Type': 'application/json' } },
      );
    }) as typeof fetch;

    await expect(api.listRooms()).rejects.toMatchObject({
      name: 'Error',
      status: 422,
      code: 'UNSATISFIABLE_CONSTRAINTS',
      reasons: ['Player locked to Team A and Team B'],
    } satisfies Partial<ApiError>);
  });
});
