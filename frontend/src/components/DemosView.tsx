import { useCallback, useEffect, useState } from 'react';
import { FileUp, RefreshCw, Trash2 } from 'lucide-react';
import { api, ApiError } from '../api';
import type { DemoUploadOut } from '../types';

interface Props {
  isAdmin: boolean;
  onError: (msg: string) => void;
}

const statusBadge: Record<DemoUploadOut['status'], string> = {
  PENDING: 'badge-warn',
  PARSING: 'badge-warn',
  PARSED: 'badge-ok',
  FAILED: 'badge-danger',
};

export function DemosView({ isAdmin, onError }: Props) {
  const [demos, setDemos] = useState<DemoUploadOut[]>([]);
  const [selected, setSelected] = useState<DemoUploadOut | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setDemos(await api.listDemos());
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to load demos.');
    }
  }, [onError]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Poll while anything is still parsing.
  useEffect(() => {
    if (!demos.some((d) => d.status === 'PENDING' || d.status === 'PARSING')) return;
    const t = setTimeout(refresh, 4000);
    return () => clearTimeout(t);
  }, [demos, refresh]);

  const open = async (id: string) => {
    try {
      setSelected(await api.getDemo(id));
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to load demo.');
    }
  };

  const handleUpload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    try {
      await api.uploadDemo(file);
      await refresh();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Upload failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack">
      <div className="card">
        <div className="card-header">
          <strong>Match Demos</strong>
          {isAdmin && (
            <label className="btn btn-primary" style={{ cursor: busy ? 'wait' : 'pointer' }}>
              <FileUp size={15} /> {busy ? 'Uploading…' : 'Upload .dem'}
              <input
                type="file"
                accept=".dem,.zip"
                hidden
                disabled={busy}
                onChange={(e) => handleUpload(e.target.files?.[0])}
              />
            </label>
          )}
        </div>
        <p className="muted small" style={{ margin: 0 }}>
          Demos from your own matches give first-party stats (ADR, KAST, opening duels, trades, utility, clutches). They
          replace third-party numbers in the balancer and power the Growth tab. Servers running MatchZy can upload
          automatically to <code>/api/demos/matchzy</code>. Chat is never read.
        </p>
      </div>

      <div className="card">
        {demos.length === 0 ? (
          <p className="muted small" style={{ margin: 0 }}>No demos yet.</p>
        ) : (
          <div className="stack" style={{ gap: '0.35rem' }}>
            {demos.map((d) => (
              <div key={d.id} className="player-row" style={{ cursor: 'pointer' }} onClick={() => open(d.id)}>
                <div>
                  <strong>{d.map_name || d.original_filename}</strong>
                  <div className="small muted">
                    {new Date(d.created_at).toLocaleString()} • {d.source === 'matchzy' ? 'MatchZy' : d.uploaded_by}
                    {d.rounds_played ? ` • ${d.rounds_played} rounds` : ''}
                    {d.error ? ` • ${d.error}` : ''}
                  </div>
                </div>
                <div className="row" style={{ gap: '0.35rem' }}>
                  <span className={`badge ${statusBadge[d.status]}`}>{d.status}</span>
                  {isAdmin && d.status === 'FAILED' && d.raw_file_available && (
                    <button
                      className="btn btn-xs"
                      title="Parse again"
                      onClick={async (e) => {
                        e.stopPropagation();
                        await api.reparseDemo(d.id).catch(() => onError('Reparse failed.'));
                        refresh();
                      }}
                    >
                      <RefreshCw size={13} />
                    </button>
                  )}
                  {isAdmin && (
                    <button
                      className="btn btn-xs"
                      title="Delete demo and its stats"
                      onClick={async (e) => {
                        e.stopPropagation();
                        await api.deleteDemo(d.id).catch(() => onError('Delete failed.'));
                        if (selected?.id === d.id) setSelected(null);
                        refresh();
                      }}
                    >
                      <Trash2 size={13} />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {selected?.players && (
        <div className="card" style={{ overflowX: 'auto' }}>
          <div className="card-header">
            <strong>
              {selected.map_name || selected.original_filename} scoreboard
            </strong>
            <span className="small muted">{selected.parser_version}</span>
          </div>
          <table className="small" style={{ width: '100%', borderCollapse: 'collapse', whiteSpace: 'nowrap' }}>
            <thead>
              <tr className="muted">
                <th style={{ textAlign: 'left' }}>Player</th>
                <th>K</th>
                <th>D</th>
                <th>A</th>
                <th>ADR</th>
                <th>KAST</th>
                <th>Open K/D</th>
                <th>Untraded deaths</th>
                <th>Util dmg</th>
                <th>Flashed</th>
                <th>Clutches</th>
              </tr>
            </thead>
            <tbody>
              {selected.players.map((p) => (
                <tr key={p.steam_id64 || p.name}>
                  <td>
                    {p.name}
                    {!p.community_player_id && <span className="muted"> (not in community)</span>}
                  </td>
                  <td style={{ textAlign: 'center' }}>{p.kills}</td>
                  <td style={{ textAlign: 'center' }}>{p.deaths}</td>
                  <td style={{ textAlign: 'center' }}>{p.assists}</td>
                  <td style={{ textAlign: 'center' }}>{p.adr?.toFixed(1) ?? '—'}</td>
                  <td style={{ textAlign: 'center' }}>{p.kast != null ? `${p.kast.toFixed(0)}%` : '—'}</td>
                  <td style={{ textAlign: 'center' }}>
                    {p.opening_kills}/{p.opening_deaths}
                  </td>
                  <td style={{ textAlign: 'center' }}>{p.untraded_deaths}</td>
                  <td style={{ textAlign: 'center' }}>{p.utility_damage}</td>
                  <td style={{ textAlign: 'center' }}>{p.enemies_flashed}</td>
                  <td style={{ textAlign: 'center' }}>
                    {p.clutches_won}/{p.clutches_played}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
