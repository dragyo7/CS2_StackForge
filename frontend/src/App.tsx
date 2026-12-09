import React, { useEffect, useState } from 'react';
import {
  Activity,
  Award,
  Film,
  LayoutDashboard,
  LogIn,
  LogOut,
  Plus,
  Server,
  Shield,
  Sprout,
  Swords,
  Trophy,
  Users,
} from 'lucide-react';
import { api, ApiError, setStoredToken } from './api';
import { LeetifyAttribution } from './components/LeetifyAttribution';
import { RatingsView } from './components/RatingsView';
import { DemosView } from './components/DemosView';
import { GrowthView } from './components/GrowthView';
import { DashboardView } from './components/DashboardView';
import { CommunityHubView } from './components/CommunityHubView';
import { LandingAuthView } from './components/LandingAuthView';
import { MatchRoomView } from './components/MatchRoomView';
import { OpsAndSettingsView } from './components/OpsAndSettingsView';
import { PlayerCardsView } from './components/PlayerCardsView';
import { PlayerRegistryView } from './components/PlayerRegistryView';
import { PlayerStatsView } from './components/PlayerStatsView';
import { SharedLineupView } from './components/SharedLineupView';
import { TrustWatchView } from './components/TrustWatchView';
import type { AuthState, FinalizedLineup, HealthResponse, MatchRoom, Player } from './types';

type Tab = 'landing' | 'dashboard' | 'community' | 'room' | 'players' | 'stats' | 'ratings' | 'growth' | 'demos' | 'cards' | 'trust' | 'ops';

export const App: React.FC = () => {
  const [tab, setTab] = useState<Tab>('room');
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [auth, setAuth] = useState<AuthState>({ authenticated: false, mode: 'local_dev_host', user: null });
  const [players, setPlayers] = useState<Player[]>([]);
  const [rooms, setRooms] = useState<MatchRoom[]>([]);
  const [activeRoomId, setActiveRoomId] = useState<string | null>(null);
  const [selectedProfileId, setSelectedProfileId] = useState<string | null>(null);
  const [newRoomTitle, setNewRoomTitle] = useState('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const [sharedView, setSharedView] = useState<{ roomTitle: string; lineup: FinalizedLineup } | null>(
    null,
  );

  const loadAll = async () => {
    try {
      const [h, me] = await Promise.all([api.health(), api.authMe()]);
      if (!me.authenticated) {
        setStoredToken(null);
      }
      setHealth(h);
      setAuth(me);
      if (me.require_auth && !me.authenticated) {
        setPlayers([]);
        setRooms([]);
        setTab('landing');
        return;
      }
      const [ps, rs] = await Promise.all([api.listPlayers(), api.listRooms()]);
      setPlayers(ps);
      setRooms(rs);
      if (rs.length > 0 && (!activeRoomId || !rs.some((r) => r.id === activeRoomId))) {
        setActiveRoomId(rs[0].id);
      }
      if (ps.length > 0 && !selectedProfileId) {
        setSelectedProfileId(ps[0].id);
      }
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Unable to reach StackForge backend.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    const init = async () => {
      const params = new URLSearchParams(window.location.search);
      const shareSlug = params.get('share');
      const sharePromise = shareSlug
        ? api
            .getSharedLineup(shareSlug)
            .then((res) => {
              if (active) setSharedView({ roomTitle: res.room_title, lineup: res.lineup });
            })
            .catch(() => {
              if (active) setErrorMsg('Shared lineup not found.');
            })
        : Promise.resolve();
      await Promise.all([sharePromise, loadAll()]);
      if (active) setLoading(false);
    };
    void init();
    return () => {
      active = false;
    };
  }, []);

  const handleOpenShareSlug = async (slug: string) => {
    try {
      const res = await api.getSharedLineup(slug);
      setSharedView({ roomTitle: res.room_title, lineup: res.lineup });
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Unable to load shared lineup.');
    }
  };

  const handleOpenProfile = (playerId: string) => {
    setSelectedProfileId(playerId);
    setSharedView(null);
    setTab('stats');
  };

  const handleCreateRoom = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    const title = newRoomTitle.trim() || `5v5 Match #${rooms.length + 1}`;
    try {
      const created = await api.createRoom(title);
      setRooms((prev) => [created, ...prev]);
      setActiveRoomId(created.id);
      setNewRoomTitle('');
      setTab('room');
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Failed to create match room.');
    }
  };

  const handleRoomUpdated = (updated: MatchRoom) => {
    setRooms((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
    setActiveRoomId(updated.id);
  };

  const refreshPlayers = async () => {
    const ps = await api.listPlayers();
    setPlayers(ps);
  };

  const handleLogout = async () => {
    try {
      await api.authLogout();
    } catch {
      // ignore
    }
    setStoredToken(null);
    const nextAuth: AuthState = {
      authenticated: false,
      mode: auth.require_auth ? 'auth_required' : 'local_dev_host',
      runtime_mode: auth.runtime_mode,
      require_auth: auth.require_auth,
      bootstrap_needed: auth.bootstrap_needed,
      user: null,
    };
    setAuth(nextAuth);
    if (auth.require_auth) {
      setPlayers([]);
      setRooms([]);
      setTab('landing');
    }
  };

  const activeRoom = rooms.find((r) => r.id === activeRoomId) || rooms[0] || null;
  const authGateActive = Boolean(auth.require_auth && !auth.authenticated);
  const canAdmin = !auth.authenticated ? !auth.require_auth : ['OWNER', 'ADMIN', 'HOST'].includes((auth.user?.role || '').toUpperCase());

  return (
    <div className="app-shell">
      <header className="topbar">
        <button
          type="button"
          className="brand link-btn"
          style={{ textDecoration: 'none', color: 'inherit' }}
          onClick={() => {
            setSharedView(null);
            setTab('landing');
          }}
        >
          <div className="brand-mark">SF</div>
          <div>
            <div className="brand-title">StackForge</div>
            <div className="brand-sub">CS2 Private 5v5 Intelligence • Random Maps</div>
          </div>
        </button>

        {!authGateActive && (
        <nav className="nav-tabs" aria-label="Primary navigation" style={{ flexWrap: 'wrap' }}>
          <button
            type="button"
            className={`nav-tab ${tab === 'dashboard' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'dashboard' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('dashboard');
            }}
          >
            <LayoutDashboard size={15} /> Dashboard
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'community' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'community' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('community');
            }}
          >
            <Users size={15} /> Community
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'room' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'room' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('room');
            }}
          >
            <Swords size={15} /> Match Room
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'players' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'players' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('players');
            }}
          >
            <Users size={15} /> Players ({players.length})
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'stats' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'stats' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('stats');
            }}
          >
            <Activity size={15} /> Player Stats
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'ratings' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'ratings' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('ratings');
            }}
          >
            <Trophy size={15} /> Ratings
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'growth' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'growth' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('growth');
            }}
          >
            <Sprout size={15} /> Growth
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'demos' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'demos' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('demos');
            }}
          >
            <Film size={15} /> Demos
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'cards' && !sharedView ? 'active' : ''}`}
            aria-current={tab === 'cards' && !sharedView ? 'page' : undefined}
            onClick={() => {
              setSharedView(null);
              setTab('cards');
            }}
          >
            <Award size={15} /> Player Cards
          </button>
          {canAdmin && (
            <>
              <button
                type="button"
                className={`nav-tab ${tab === 'trust' && !sharedView ? 'active' : ''}`}
                aria-current={tab === 'trust' && !sharedView ? 'page' : undefined}
                onClick={() => {
                  setSharedView(null);
                  setTab('trust');
                }}
              >
                <Shield size={15} /> Trust Watch
              </button>
              <button
                type="button"
                className={`nav-tab ${tab === 'ops' && !sharedView ? 'active' : ''}`}
                aria-current={tab === 'ops' && !sharedView ? 'page' : undefined}
                onClick={() => {
                  setSharedView(null);
                  setTab('ops');
                }}
              >
                <Server size={15} /> Ops &amp; Keys
              </button>
            </>
          )}
        </nav>
        )}

        <div className="topbar-meta">
          {health && (
            <>
              <span className={`badge ${health.providers.leetify !== 'not_configured' ? 'badge-ok' : ''}`}>
                Leetify: {health.providers.leetify === 'configured' ? 'Keyed' : 'Public'}
              </span>
              <span className={`badge ${health.providers.steam === 'configured' ? 'badge-ok' : ''}`}>
                Steam: {health.providers.steam === 'configured' ? 'Keyed' : 'Off'}
              </span>
            </>
          )}
          {auth.authenticated && auth.user ? (
            <button className="btn btn-xs" onClick={handleLogout} title="Sign out">
              <LogOut size={12} /> {auth.user.username}
            </button>
          ) : (
            <button
              className="btn btn-xs btn-primary"
              onClick={() => {
                setSharedView(null);
                setTab('landing');
              }}
            >
              <LogIn size={12} /> Account
            </button>
          )}
        </div>
      </header>

      <main className="main-content">
        {errorMsg && (
          <div className="alert alert-danger" role="alert" style={{ marginBottom: '1rem' }}>
            <span>{errorMsg}</span>
            <button type="button" className="btn btn-xs" onClick={() => setErrorMsg(null)}>
              Dismiss
            </button>
          </div>
        )}

        {loading ? (
          <div className="card" style={{ textAlign: 'center', padding: '3rem' }}>
            <p className="muted">Loading StackForge...</p>
          </div>
        ) : sharedView ? (
          <SharedLineupView
            roomTitle={sharedView.roomTitle}
            lineup={sharedView.lineup}
            onBack={() => {
              setSharedView(null);
              window.history.replaceState({}, '', '/');
            }}
          />
        ) : tab === 'landing' || authGateActive ? (
          <LandingAuthView
            auth={auth}
            onAuthChanged={(next) => {
              setAuth(next);
              void loadAll();
            }}
            onEnterApp={() => setTab('room')}
            onError={setErrorMsg}
          />
        ) : tab === 'dashboard' ? (
          <DashboardView
            health={health}
            players={players}
            rooms={rooms}
            newRoomTitle={newRoomTitle}
            onNewRoomTitleChange={setNewRoomTitle}
            onCreateRoom={handleCreateRoom}
            onOpenRoom={(roomId) => {
              setActiveRoomId(roomId);
              setTab('room');
            }}
            onOpenProfile={handleOpenProfile}
            onOpenPlayers={() => setTab('players')}
            onError={setErrorMsg}
            onRefreshPlayers={refreshPlayers}
          />
        ) : tab === 'community' ? (
          <CommunityHubView
            auth={auth}
            players={players}
            canAdmin={canAdmin}
            onCommunityChanged={loadAll}
            onRefreshPlayers={refreshPlayers}
            onOpenProfile={handleOpenProfile}
            onError={setErrorMsg}
          />
        ) : tab === 'players' ? (
          <PlayerRegistryView
            players={players}
            onRefresh={refreshPlayers}
            onOpenProfile={handleOpenProfile}
            onError={setErrorMsg}
          />
        ) : tab === 'ratings' ? (
          <RatingsView onError={setErrorMsg} />
        ) : tab === 'growth' ? (
          <GrowthView players={players} onError={setErrorMsg} />
        ) : tab === 'demos' ? (
          <DemosView isAdmin={canAdmin} onError={setErrorMsg} />
        ) : tab === 'stats' ? (
          <PlayerStatsView
            players={players}
            selectedPlayerId={selectedProfileId}
            onSelectPlayerId={setSelectedProfileId}
            onRefreshPlayers={refreshPlayers}
            onError={setErrorMsg}
          />
        ) : tab === 'cards' ? (
          <PlayerCardsView
            players={players}
            onRefreshPlayers={refreshPlayers}
            onOpenProfile={handleOpenProfile}
            onError={setErrorMsg}
          />
        ) : tab === 'trust' ? (
          <TrustWatchView
            players={players}
            onOpenProfile={handleOpenProfile}
            onError={setErrorMsg}
          />
        ) : tab === 'ops' ? (
          <OpsAndSettingsView
            onRefreshPlayers={refreshPlayers}
            onOpenProfile={handleOpenProfile}
            onError={setErrorMsg}
          />
        ) : activeRoom ? (
          <div className="stack">
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <div className="row">
                <label htmlFor="active-room-select" className="small muted">Active Room:</label>
                <select
                  id="active-room-select"
                  className="select"
                  style={{ width: '240px' }}
                  value={activeRoom.id}
                  onChange={(e) => setActiveRoomId(e.target.value)}
                >
                  {rooms.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.title} ({r.selected_count}/10 • {r.status})
                    </option>
                  ))}
                </select>
              </div>
              <form onSubmit={handleCreateRoom} className="row">
                <input
                  className="input"
                  aria-label="New match room title"
                  style={{ width: '190px' }}
                  placeholder="New room title..."
                  value={newRoomTitle}
                  onChange={(e) => setNewRoomTitle(e.target.value)}
                />
                <button type="submit" className="btn btn-sm">
                  <Plus size={14} /> New Room
                </button>
              </form>
            </div>
            <MatchRoomView
              key={activeRoom.id}
              room={activeRoom}
              players={players}
              canAdmin={canAdmin}
              onRoomUpdated={handleRoomUpdated}
              onRefreshPlayers={refreshPlayers}
              onError={setErrorMsg}
              onOpenShareSlug={handleOpenShareSlug}
              onOpenProfile={handleOpenProfile}
            />
          </div>
        ) : (
          <div className="card" style={{ textAlign: 'center', padding: '3rem 1.5rem', maxWidth: '640px', margin: '1rem auto' }}>
            <h2>Start Your CS2 5v5 Match Room</h2>
            <p className="muted" style={{ margin: '0.6rem auto 1.2rem' }}>
              Create a match room, pick 10 players from your saved roster (or import your Google Sheet),
              generate balanced teams across all 126 partitions, handle swaps/remakes, and copy the Discord lineup.
            </p>
            <form onSubmit={handleCreateRoom} className="row" style={{ justifyContent: 'center' }}>
              <input
                className="input"
                style={{ width: '260px' }}
                placeholder="Match room name (e.g. Tonight's 5v5)"
                value={newRoomTitle}
                onChange={(e) => setNewRoomTitle(e.target.value)}
              />
              <button type="submit" className="btn btn-primary">
                <Plus size={16} /> Create Match Room
              </button>
            </form>
          </div>
        )}
      </main>
      <footer className="row" style={{ justifyContent: 'center', gap: '0.75rem', padding: '1rem 0 1.5rem' }}>
        <LeetifyAttribution />
        <span className="small muted">Leetify data is cached for at most 8 hours.</span>
      </footer>
    </div>
  );
};
