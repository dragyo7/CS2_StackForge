import React, { useEffect, useState } from 'react';
import {
  Check,
  Copy,
  KeyRound,
  Plus,
  RefreshCw,
  Shield,
  Ticket,
  Trash2,
  Trophy,
  UserCheck,
  Users,
} from 'lucide-react';
import { api, ApiError, getActiveCommunityId, setActiveCommunityId } from '../api';
import type { AuthState, AvailabilityStatus, ChemistryPair, CommunityStandingsResponse, Player } from '../types';
import { PlayerAvatar } from './PlayerAvatar';

interface Props {
  auth: AuthState;
  players: Player[];
  canAdmin: boolean;
  onCommunityChanged: () => Promise<void>;
  onRefreshPlayers: () => Promise<void>;
  onOpenProfile: (playerId: string) => void;
  onError: (msg: string) => void;
}

const AVAIL_LABELS: Record<AvailabilityStatus, { label: string; cls: string }> = {
  AVAILABLE: { label: 'Available', cls: 'badge-ok' },
  IN_QUEUE: { label: 'In Queue', cls: 'badge-a' },
  MAYBE: { label: 'Maybe', cls: 'badge-warn' },
  UNAVAILABLE: { label: 'Unavailable', cls: 'badge-danger' },
};

export const CommunityHubView: React.FC<Props> = ({
  auth,
  players,
  canAdmin,
  onCommunityChanged,
  onRefreshPlayers,
  onOpenProfile,
  onError,
}) => {
  const [communities, setCommunities] = useState<any[]>([]);
  const [overview, setOverview] = useState<any | null>(null);
  const [standings, setStandings] = useState<CommunityStandingsResponse | null>(null);
  const [chemistry, setChemistry] = useState<{ total_matches_analyzed: number; minimum_sample_threshold: number; pairs: ChemistryPair[] } | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  // Moderator Elo adjustment & voiding
  const [eloPlayerId, setEloPlayerId] = useState('');
  const [eloDelta, setEloDelta] = useState('15');
  const [eloReason, setEloReason] = useState('');
  const [voidRoomId, setVoidRoomId] = useState<string | null>(null);
  const [voidReason, setVoidReason] = useState('');

  // Demo parser upload
  const [demoResult, setDemoResult] = useState<Awaited<ReturnType<typeof api.analyzeDemo>> | null>(null);

  // Create community form
  const [newCommName, setNewCommName] = useState('');
  const [newCommDesc, setNewCommDesc] = useState('');
  const [newCommVis, setNewCommVis] = useState<'PRIVATE' | 'INVITE_ONLY'>('PRIVATE');

  // Create invite form
  const [invLabel, setInvLabel] = useState('');
  const [invRole, setInvRole] = useState<'MEMBER' | 'ADMIN'>('MEMBER');
  const [invMaxUses, setInvMaxUses] = useState('10');
  const [copiedCode, setCopiedCode] = useState<string | null>(null);

  // Redeem invite / admin Steam link
  const [redeemCode, setRedeemCode] = useState('');
  const [memberSteamEdits, setMemberSteamEdits] = useState<Record<string, string>>({});

  const loadHub = async () => {
    try {
      const [commsRes, ovRes, stRes, chemRes] = await Promise.all([
        api.listCommunities(),
        api.communityOverview(),
        api.communityStandings(),
        api.communityChemistry().catch(() => null),
      ]);
      setCommunities(commsRes.communities || []);
      setOverview(ovRes);
      setStandings(stRes);
      setChemistry(chemRes);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to load community hub.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadHub();
  }, [auth.authenticated, auth.user?.id]);

  const handleSelectCommunity = async (communityId: string) => {
    setBusyKey('switch');
    try {
      setActiveCommunityId(communityId);
      await onCommunityChanged();
      await loadHub();
      setBanner('Switched active private community.');
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Could not switch community.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateCommunity = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newCommName.trim()) return;
    setBusyKey('create-comm');
    try {
      const created = await api.createCommunity(newCommName.trim(), newCommDesc.trim(), newCommVis);
      setNewCommName('');
      setNewCommDesc('');
      setActiveCommunityId(created.id);
      await onCommunityChanged();
      await loadHub();
      setBanner(`Created private community "${created.name}".`);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to create community.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyKey('create-invite');
    try {
      const created = await api.createInvite({
        label: invLabel.trim() || undefined,
        target_role: invRole,
        max_uses: Number(invMaxUses) || 10,
      });
      setInvLabel('');
      await loadHub();
      setBanner(`Created invite code ${created.invite_code} (${created.target_role}).`);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to create invite.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleRevokeInvite = async (inviteId: string) => {
    setBusyKey(`revoke:${inviteId}`);
    try {
      await api.revokeInvite(inviteId);
      await loadHub();
      setBanner('Invite revoked.');
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to revoke invite.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleAcceptInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!redeemCode.trim()) return;
    setBusyKey('accept-invite');
    try {
      const res = await api.acceptInvite(redeemCode.trim());
      setRedeemCode('');
      setActiveCommunityId(res.community_id);
      await onCommunityChanged();
      await loadHub();
      setBanner(`Joined "${res.community_name}" as ${res.assigned_role}.`);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Could not redeem invite code.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleRoleChange = async (userId: string, role: string) => {
    setBusyKey(`role:${userId}`);
    try {
      await api.updateUserRole(userId, role);
      await loadHub();
      setBanner(`Updated user role to ${role}.`);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to update member role.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleAvailabilityChange = async (playerId: string, status: AvailabilityStatus) => {
    setBusyKey(`avail:${playerId}`);
    try {
      await api.updatePlayerAvailability(playerId, status);
      await Promise.all([onRefreshPlayers(), loadHub()]);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to update availability.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleUnlinkSteam = async () => {
    setBusyKey('link-steam');
    try {
      await api.linkMySteam(null);
      await onCommunityChanged();
      await loadHub();
      setBanner('Cleared SteamID64 link.');
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to clear SteamID64 link.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleAdminBindSteam = async (userId: string) => {
    setBusyKey(`steam:${userId}`);
    try {
      const val = (memberSteamEdits[userId] ?? '').trim();
      const res = await api.adminLinkUserSteam(userId, val || null);
      await onCommunityChanged();
      await loadHub();
      setBanner(res.linked_steam_id64 ? `Bound SteamID64 ${res.linked_steam_id64}.` : 'Cleared member SteamID64 binding.');
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to bind member SteamID64.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleAdjustElo = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!eloPlayerId || !eloReason.trim()) return;
    setBusyKey('adjust-elo');
    try {
      await api.adjustCommunityElo(eloPlayerId, Number(eloDelta) || 0, eloReason.trim());
      setEloReason('');
      await loadHub();
      setBanner('Recorded moderator Community Elo adjustment in audit trail.');
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to adjust Community Elo.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleVoidResult = async (roomId: string) => {
    if (!voidReason.trim()) return;
    setBusyKey(`void:${roomId}`);
    try {
      await api.voidRoomResult(roomId, voidReason.trim());
      setVoidRoomId(null);
      setVoidReason('');
      await loadHub();
      setBanner('Voided match result and recalculated Community Elo standings.');
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to void match result.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleDemoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusyKey('demo-upload');
    setDemoResult(null);
    try {
      const res = await api.analyzeDemo(file);
      setDemoResult(res);
      setBanner(`Demo validated (${res.validation.header}, ${res.status}).`);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to analyze demo file.');
    } finally {
      setBusyKey(null);
      e.target.value = '';
    }
  };

  if (loading) {
    return (
      <div className="card" style={{ padding: '2rem', textAlign: 'center' }}>
        <p className="muted">Loading community standings, availability, and membership...</p>
      </div>
    );
  }

  const activeCommId = getActiveCommunityId() || overview?.community?.id || '';
  const availCounts = overview?.community?.availability_counts || {
    AVAILABLE: 0,
    IN_QUEUE: 0,
    MAYBE: 0,
    UNAVAILABLE: 0,
  };

  return (
    <div className="stack">
      {banner && (
        <div className="alert alert-ok" style={{ justifyContent: 'space-between' }}>
          <span className="small">{banner}</span>
          <button type="button" className="btn btn-xs" onClick={() => setBanner(null)}>
            Dismiss
          </button>
        </div>
      )}

      {/* Community Header & Switcher */}
      <div className="card">
        <div className="card-header">
          <div>
            <h2>
              <Users size={18} style={{ verticalAlign: 'text-bottom', marginRight: '0.4rem' }} />
              {overview?.community?.name || 'Private CS2 Community'}
            </h2>
            <p className="small muted" style={{ margin: '0.2rem 0 0' }}>
              Visibility: <strong>{overview?.community?.visibility || 'PRIVATE'}</strong> •{' '}
              {overview?.community?.description || 'Private 5v5 matchmaking stack with separate community standings.'}
            </p>
          </div>
          <div className="row" style={{ gap: '0.45rem', flexWrap: 'wrap' }}>
            {communities.length > 0 && (
              <>
                <label htmlFor="community-switcher" className="small muted">Active Stack:</label>
                <select
                  id="community-switcher"
                  className="select"
                  style={{ width: 'auto' }}
                  value={activeCommId}
                  disabled={busyKey === 'switch'}
                  onChange={(e) => handleSelectCommunity(e.target.value)}
                >
                  {communities.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} ({c.active_players} players)
                    </option>
                  ))}
                </select>
              </>
            )}
            <button type="button" className="btn btn-sm" onClick={loadHub}>
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        </div>

        <div className="cs2-kpi-grid">
          <div className="cs2-kpi">
            <span className="small muted">Available Now</span>
            <strong className="mono" style={{ color: 'var(--ok)' }}>{availCounts.AVAILABLE}</strong>
            <span className="small muted">Ready for 10-man</span>
          </div>
          <div className="cs2-kpi">
            <span className="small muted">In Queue</span>
            <strong className="mono" style={{ color: 'var(--team-a)' }}>{availCounts.IN_QUEUE}</strong>
            <span className="small muted">Waiting in lobby</span>
          </div>
          <div className="cs2-kpi">
            <span className="small muted">Maybe / Sub</span>
            <strong className="mono" style={{ color: 'var(--accent-amber)' }}>{availCounts.MAYBE}</strong>
            <span className="small muted">Tentative</span>
          </div>
          <div className="cs2-kpi">
            <span className="small muted">Recorded 5v5 Matches</span>
            <strong className="mono">{standings?.total_matches_recorded || 0}</strong>
            <span className="small muted">Private community history</span>
          </div>
        </div>
      </div>

      {/* Standings & Match History (Visible to ALL Members & Admins) */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <h3>
              <Trophy size={16} style={{ verticalAlign: 'text-bottom', marginRight: '0.35rem' }} />
              Community Standings
            </h3>
            <span className="badge">Separate from Valve / FACEIT</span>
          </div>
          <p className="small muted" style={{ marginTop: 0 }}>
            {standings?.separation_note}
          </p>
          {!standings || standings.standings.length === 0 ? (
            <p className="muted small" style={{ margin: 0 }}>
              No community match results recorded yet. Complete a Match Room and save its post-match score.
            </p>
          ) : (
            <div style={{ overflowX: 'auto', maxHeight: '300px' }}>
              <table className="standings-table">
                <thead>
                  <tr>
                    <th>Player</th>
                    <th>W-L-T</th>
                    <th>Win%</th>
                    <th>RD</th>
                    <th>MVP</th>
                    <th>Elo (Conf)</th>
                  </tr>
                </thead>
                <tbody>
                  {standings.standings.map((row) => (
                    <tr key={row.community_player_id}>
                      <td>
                        <button type="button" className="link-btn" onClick={() => onOpenProfile(row.community_player_id)}>
                          {row.display_name}
                        </button>
                        {row.elo_tier && (
                          <div className="small muted">{row.elo_tier}</div>
                        )}
                      </td>
                      <td className="mono">{row.wins}-{row.losses}-{row.ties}</td>
                      <td className="mono">{row.win_pct.toFixed(0)}%</td>
                      <td className="mono">{row.round_diff >= 0 ? `+${row.round_diff}` : row.round_diff}</td>
                      <td className="mono">{row.mvp_count ?? 0}</td>
                      <td className="mono">
                        {row.community_internal_rating.toFixed(0)}
                        {typeof row.last_elo_delta === 'number' && row.last_elo_delta !== 0 && (
                          <span className="small muted"> ({row.last_elo_delta > 0 ? `+${row.last_elo_delta.toFixed(0)}` : row.last_elo_delta.toFixed(0)})</span>
                        )}
                        {typeof row.elo_confidence === 'number' && (
                          <div className="small muted">{(row.elo_confidence * 100).toFixed(0)}% conf</div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h3>Recent Community Match History</h3>
            <span className="badge mono">{standings?.recent_matches?.length || 0} shown</span>
          </div>
          {!standings || standings.recent_matches.length === 0 ? (
            <p className="muted small" style={{ margin: 0 }}>
              Completed private matches will appear here with random map played and final score.
            </p>
          ) : (
            <div className="stack" style={{ gap: '0.55rem', maxHeight: '340px', overflowY: 'auto' }}>
              {standings.recent_matches.map((m) => (
                <div key={m.id} className="player-row" style={{ padding: '0.55rem 0.65rem', flexDirection: 'column', alignItems: 'stretch', gap: '0.35rem' }}>
                  <div className="row-between">
                    <div>
                      <div className="row" style={{ gap: '0.4rem', flexWrap: 'wrap' }}>
                        <strong className="mono small">{m.map_played}</strong>
                        <span className={`badge ${m.winner_side === 'A' ? 'badge-a' : m.winner_side === 'B' ? 'badge-warn' : ''}`}>
                          {m.winner_side === 'TIE' ? 'TIE' : `Team ${m.winner_side} Win`}
                        </span>
                        {m.mvp && (
                          <span className="badge" title={m.mvp.rationale}>
                            MVP: {m.mvp.display_name}
                          </span>
                        )}
                        {m.validation_status && m.validation_status !== 'RECORDED' && (
                          <span className="badge">{m.validation_status}</span>
                        )}
                      </div>
                      <div className="small muted">
                        {new Date(m.played_at).toLocaleString()} • {m.result_source}
                      </div>
                    </div>
                    <div className="row" style={{ gap: '0.45rem' }}>
                      <strong className="mono">
                        {m.team_a_score} : {m.team_b_score}
                      </strong>
                      {canAdmin && m.validation_status !== 'VOIDED' && (
                        <button
                          type="button"
                          className="btn btn-xs"
                          onClick={() => {
                            setVoidRoomId(voidRoomId === m.room_id ? null : m.room_id);
                            setVoidReason('');
                          }}
                        >
                          Void
                        </button>
                      )}
                    </div>
                  </div>
                  {(m.team_a?.length || m.team_b?.length) ? (
                    <div className="small muted" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.35rem' }}>
                      <span>A: {(m.team_a || []).map((p) => p.display_name).join(', ')}</span>
                      <span>B: {(m.team_b || []).map((p) => p.display_name).join(', ')}</span>
                    </div>
                  ) : null}
                  {canAdmin && voidRoomId === m.room_id && (
                    <div className="row" style={{ gap: '0.35rem', marginTop: '0.2rem' }}>
                      <input
                        className="input"
                        aria-label={`Void reason for match ${m.map_played}`}
                        placeholder="Moderator reason for voiding result..."
                        value={voidReason}
                        onChange={(e) => setVoidReason(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn btn-xs btn-danger"
                        disabled={busyKey === `void:${m.room_id}` || voidReason.trim().length < 3}
                        onClick={() => handleVoidResult(m.room_id)}
                      >
                        Confirm Void
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Community Teammate Chemistry */}
      <div className="card">
        <div className="card-header">
          <div>
            <h3>Teammate Chemistry &amp; Shared History</h3>
            <p className="small muted" style={{ margin: '0.2rem 0 0' }}>
              Observed from historical same-team community matches ({chemistry?.total_matches_analyzed || 0} matches analyzed; reliable pairs require &ge; {chemistry?.minimum_sample_threshold ?? 3} shared matches).
            </p>
          </div>
          <span className="badge mono">{chemistry?.pairs?.length || 0} pairs</span>
        </div>
        {!chemistry || chemistry.pairs.length === 0 ? (
          <p className="muted small" style={{ margin: 0 }}>
            Not enough shared community match history yet to evaluate duo chemistry reliably.
          </p>
        ) : (
          <div className="grid-2" style={{ gap: '0.5rem' }}>
            {chemistry.pairs.slice(0, 8).map((pair) => (
              <div key={`${pair.player_a_id}:${pair.player_b_id}`} className="player-row" style={{ padding: '0.55rem 0.7rem', alignItems: 'flex-start' }}>
                <div>
                  <strong className="small">{pair.player_a_name} + {pair.player_b_name}</strong>
                  <div className="small muted">{pair.insight}</div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <span className="badge mono">{pair.wins}-{pair.losses}-{pair.ties}</span>
                  <div className="small muted">{pair.confidence_tier}</div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Player Availability Board & Self Steam Link */}
      <div className="card">
        <div className="card-header">
          <div>
            <h3>
              <UserCheck size={16} style={{ verticalAlign: 'text-bottom', marginRight: '0.35rem' }} />
              Lobby Availability Roster ({players.length})
            </h3>
            <p className="small muted" style={{ margin: '0.2rem 0 0' }}>
              {canAdmin
                ? 'Hosts & moderators can update any player availability or bind verified SteamID64s below.'
                : auth.user?.linked_steam_id64
                  ? `Linked SteamID64: ${auth.user.linked_steam_id64} (host/OpenID verified) — toggle your availability below.`
                  : 'Ask your community host/admin to bind your SteamID64 (or verify via Steam OpenID) to toggle your own availability.'}
            </p>
          </div>
          {auth.authenticated && auth.user?.linked_steam_id64 && (
            <button type="button" className="btn btn-xs" disabled={busyKey === 'link-steam'} onClick={handleUnlinkSteam}>
              Unlink My Steam ({auth.user.linked_steam_id64})
            </button>
          )}
        </div>

        <div className="stack" style={{ gap: '0.4rem', maxHeight: '300px', overflowY: 'auto' }}>
          {players.map((p) => {
            const av = (p.availability_status || 'AVAILABLE') as AvailabilityStatus;
            const badge = AVAIL_LABELS[av] || AVAIL_LABELS.AVAILABLE;
            const canEditThis = canAdmin || Boolean(auth.user?.linked_steam_id64 && p.steam_id64 === auth.user.linked_steam_id64);
            return (
              <div key={p.id} className="player-row" style={{ padding: '0.45rem 0.65rem' }}>
                <div className="row" style={{ gap: '0.5rem' }}>
                  <PlayerAvatar name={p.display_name} avatarUrl={p.avatar_url} role={p.primary_role} size={28} />
                  <div>
                    <button type="button" className="link-btn" onClick={() => onOpenProfile(p.id)}>
                      {p.display_name}
                    </button>
                    <div className="small muted">
                      {p.primary_role || 'Flex'} • {p.normalized_strength != null ? `Str ${p.normalized_strength.toFixed(1)}` : 'Insufficient Data'}
                    </div>
                  </div>
                </div>
                <div className="row" style={{ gap: '0.4rem' }}>
                  <span className={`badge ${badge.cls}`}>{badge.label}</span>
                  {canEditThis && (
                    <select
                      className="select"
                      aria-label={`Availability for ${p.display_name}`}
                      style={{ width: 'auto', padding: '0.25rem 0.45rem', fontSize: '0.78rem' }}
                      value={av}
                      disabled={busyKey === `avail:${p.id}`}
                      onChange={(e) => handleAvailabilityChange(p.id, e.target.value as AvailabilityStatus)}
                    >
                      <option value="AVAILABLE">Available</option>
                      <option value="IN_QUEUE">In Queue</option>
                      <option value="MAYBE">Maybe</option>
                      <option value="UNAVAILABLE">Unavailable</option>
                    </select>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Invite Redemption for Signed-In Members */}
      {auth.authenticated && (
        <div className="card">
          <div className="card-header" style={{ marginBottom: '0.4rem' }}>
            <div>
              <h4>
                <Ticket size={15} style={{ verticalAlign: 'text-bottom', marginRight: '0.35rem' }} />
                Join Another Private Stack With Invite Code
              </h4>
            </div>
            <form onSubmit={handleAcceptInvite} className="row" style={{ gap: '0.4rem' }}>
              <input
                className="input mono"
                aria-label="Community invite code"
                style={{ width: '200px' }}
                placeholder="SF-XXXXXXXXXX"
                value={redeemCode}
                onChange={(e) => setRedeemCode(e.target.value)}
              />
              <button type="submit" className="btn btn-sm btn-primary" disabled={busyKey === 'accept-invite' || !redeemCode.trim()}>
                Redeem Invite
              </button>
            </form>
          </div>
        </div>
      )}

      {/* Host & Moderator Administration (Invites, Roles, New Community) */}
      {canAdmin && (
        <div className="grid-2">
          <div className="card">
            <h3 style={{ marginBottom: '0.55rem' }}>
              <KeyRound size={15} style={{ verticalAlign: 'text-bottom', marginRight: '0.35rem' }} />
              Private Invitations
            </h3>
            <form onSubmit={handleCreateInvite} className="stack" style={{ gap: '0.45rem', marginBottom: '0.75rem' }}>
              <div className="row" style={{ gap: '0.4rem', flexWrap: 'wrap' }}>
                <input
                  className="input"
                  aria-label="Invite label"
                  style={{ flex: 1, minWidth: '140px' }}
                  placeholder="Label (e.g. Friday 10-man)"
                  value={invLabel}
                  onChange={(e) => setInvLabel(e.target.value)}
                />
                <select
                  className="select"
                  aria-label="Invite role"
                  style={{ width: 'auto' }}
                  value={invRole}
                  onChange={(e) => setInvRole(e.target.value as 'MEMBER' | 'ADMIN')}
                >
                  <option value="MEMBER">Member</option>
                  <option value="ADMIN">Moderator (Admin)</option>
                </select>
                <input
                  className="input mono"
                  aria-label="Invite max uses"
                  type="number"
                  min={1}
                  max={100}
                  style={{ width: '74px' }}
                  value={invMaxUses}
                  onChange={(e) => setInvMaxUses(e.target.value)}
                />
                <button type="submit" className="btn btn-sm btn-primary" disabled={busyKey === 'create-invite'}>
                  <Plus size={13} /> Issue Invite
                </button>
              </div>
            </form>

            {(overview?.invites || []).length === 0 ? (
              <p className="muted small" style={{ margin: 0 }}>No community invites issued yet.</p>
            ) : (
              <div className="stack" style={{ gap: '0.35rem', maxHeight: '220px', overflowY: 'auto' }}>
                {(overview?.invites || []).map((inv: any) => (
                  <div key={inv.id} className="player-row" style={{ padding: '0.45rem 0.6rem' }}>
                    <div>
                      <div className="row" style={{ gap: '0.35rem' }}>
                        <code className="mono small">{inv.invite_code}</code>
                        <span className={`badge ${inv.status === 'ACTIVE' ? 'badge-ok' : 'badge-warn'}`}>{inv.status}</span>
                        <span className="badge">{inv.target_role}</span>
                      </div>
                      <div className="small muted">
                        {inv.label || 'Community invite'} • Uses {inv.uses_count}/{inv.max_uses}
                      </div>
                    </div>
                    <div className="row" style={{ gap: '0.25rem' }}>
                      <button
                        type="button"
                        className="btn btn-xs"
                        aria-label={`Copy invite ${inv.invite_code}`}
                        onClick={async () => {
                          await navigator.clipboard.writeText(inv.invite_code);
                          setCopiedCode(inv.id);
                          setTimeout(() => setCopiedCode(null), 1500);
                        }}
                      >
                        {copiedCode === inv.id ? <Check size={12} /> : <Copy size={12} />}
                      </button>
                      {!inv.revoked && (
                        <button
                          type="button"
                          className="btn btn-xs btn-danger"
                          aria-label={`Revoke invite ${inv.invite_code}`}
                          disabled={busyKey === `revoke:${inv.id}`}
                          onClick={() => handleRevokeInvite(inv.id)}
                        >
                          <Trash2 size={12} />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card">
            <h3 style={{ marginBottom: '0.55rem' }}>
              <Shield size={15} style={{ verticalAlign: 'text-bottom', marginRight: '0.35rem' }} />
              Member Accounts &amp; Roles
            </h3>
            {(overview?.users || []).length === 0 ? (
              <p className="muted small" style={{ margin: 0 }}>No registered user accounts yet.</p>
            ) : (
              <div className="stack" style={{ gap: '0.35rem', maxHeight: '220px', overflowY: 'auto', marginBottom: '0.85rem' }}>
                {(overview?.users || []).map((u: any) => (
                  <div key={u.id} className="player-row" style={{ padding: '0.45rem 0.6rem', flexDirection: 'column', alignItems: 'stretch', gap: '0.35rem' }}>
                    <div className="row-between">
                      <div>
                        <strong className="small">{u.username}</strong>
                        <div className="small muted">
                          {u.email} {u.linked_steam_id64 ? `• Steam: ${u.linked_steam_id64}` : ''}
                        </div>
                      </div>
                      <select
                        className="select"
                        aria-label={`Role for ${u.username}`}
                        style={{ width: 'auto', padding: '0.25rem 0.45rem', fontSize: '0.78rem' }}
                        value={u.role}
                        disabled={busyKey === `role:${u.id}`}
                        onChange={(e) => handleRoleChange(u.id, e.target.value)}
                      >
                        <option value="MEMBER">Member</option>
                        <option value="ADMIN">Moderator (Admin)</option>
                        <option value="OWNER">Host (Owner)</option>
                      </select>
                    </div>
                    <div className="row" style={{ gap: '0.35rem' }}>
                      <input
                        className="input mono"
                        aria-label={`SteamID64 for ${u.username}`}
                        style={{ padding: '0.22rem 0.45rem', fontSize: '0.75rem' }}
                        placeholder={u.linked_steam_id64 || 'Bind verified SteamID64...'}
                        value={memberSteamEdits[u.id] ?? ''}
                        onChange={(e) => setMemberSteamEdits((prev) => ({ ...prev, [u.id]: e.target.value }))}
                      />
                      <button
                        type="button"
                        className="btn btn-xs"
                        disabled={busyKey === `steam:${u.id}`}
                        onClick={() => handleAdminBindSteam(u.id)}
                      >
                        Bind Steam
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <div className="divider" />
            <h4 style={{ marginBottom: '0.45rem' }}>Create New Private Stack</h4>
            <form onSubmit={handleCreateCommunity} className="stack" style={{ gap: '0.4rem' }}>
              <div className="row" style={{ gap: '0.4rem' }}>
                <input
                  className="input"
                  aria-label="New private community name"
                  placeholder="Community name..."
                  value={newCommName}
                  onChange={(e) => setNewCommName(e.target.value)}
                />
                <select
                  className="select"
                  aria-label="New community visibility"
                  style={{ width: 'auto' }}
                  value={newCommVis}
                  onChange={(e) => setNewCommVis(e.target.value as 'PRIVATE' | 'INVITE_ONLY')}
                >
                  <option value="PRIVATE">Private</option>
                  <option value="INVITE_ONLY">Invite Only</option>
                </select>
              </div>
              <div className="row" style={{ gap: '0.4rem' }}>
                <input
                  className="input"
                  aria-label="New community description"
                  placeholder="Description (optional)"
                  value={newCommDesc}
                  onChange={(e) => setNewCommDesc(e.target.value)}
                />
                <button type="submit" className="btn btn-sm" disabled={busyKey === 'create-comm' || !newCommName.trim()}>
                  <Plus size={13} /> Create
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {canAdmin && (
        <div className="grid-2">
          <div className="card">
            <h3 style={{ marginBottom: '0.35rem' }}>Moderator Community Elo Adjustment</h3>
            <p className="small muted" style={{ marginTop: 0 }}>
              Bounded adjustment (&plusmn;200) logged to the community audit trail. External FACEIT/Premier ratings remain untouched.
            </p>
            <form onSubmit={handleAdjustElo} className="stack" style={{ gap: '0.45rem' }}>
              <div className="row" style={{ gap: '0.4rem' }}>
                <select
                  className="select"
                  aria-label="Player for Elo adjustment"
                  value={eloPlayerId}
                  onChange={(e) => setEloPlayerId(e.target.value)}
                >
                  <option value="">Select player...</option>
                  {players.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.display_name}
                    </option>
                  ))}
                </select>
                <input
                  className="input mono"
                  type="number"
                  min={-200}
                  max={200}
                  aria-label="Elo delta"
                  style={{ width: '95px' }}
                  value={eloDelta}
                  onChange={(e) => setEloDelta(e.target.value)}
                />
              </div>
              <div className="row" style={{ gap: '0.4rem' }}>
                <input
                  className="input"
                  aria-label="Reason for Elo adjustment"
                  placeholder="Audit reason (min 3 chars)..."
                  value={eloReason}
                  onChange={(e) => setEloReason(e.target.value)}
                />
                <button
                  type="submit"
                  className="btn btn-sm btn-primary"
                  disabled={busyKey === 'adjust-elo' || !eloPlayerId || eloReason.trim().length < 3}
                >
                  Apply Delta
                </button>
              </div>
            </form>
          </div>

          <div className="card">
            <h3 style={{ marginBottom: '0.35rem' }}>CS2 Demo Validation &amp; Parser</h3>
            <p className="small muted" style={{ marginTop: 0 }}>
              Validate `.dem` / `.dem.bz2` uploads safely inside bounded workers without fabricating statistics.
            </p>
            <label className="btn btn-sm" style={{ display: 'inline-flex', cursor: 'pointer' }}>
              {busyKey === 'demo-upload' ? 'Validating demo...' : 'Upload .dem / .dem.bz2'}
              <input
                type="file"
                accept=".dem,.bz2,.dem.bz2"
                style={{ display: 'none' }}
                disabled={busyKey === 'demo-upload'}
                onChange={handleDemoUpload}
              />
            </label>
            {demoResult && (
              <div className="stack" style={{ gap: '0.25rem', marginTop: '0.65rem' }}>
                <div className="small">
                  <strong>Status:</strong> <span className="badge mono">{demoResult.status}</span>{' '}
                  <strong>Header:</strong> <span className="mono">{demoResult.validation.header}</span>
                </div>
                <div className="small muted mono">
                  {demoResult.validation.filename} • {(demoResult.validation.decompressed_bytes / 1024).toFixed(1)} KB • sha256:{demoResult.validation.sha256.slice(0, 12)}...
                </div>
                {demoResult.message && <p className="small muted" style={{ margin: 0 }}>{demoResult.message}</p>}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
