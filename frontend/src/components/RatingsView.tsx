import { useEffect, useState } from 'react';
import { TrendingDown, TrendingUp, Trophy } from 'lucide-react';
import { api, ApiError } from '../api';
import type { OutcomeRatingsResponse } from '../types';

interface Props {
  onError: (msg: string) => void;
}

const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`);

export function RatingsView({ onError }: Props) {
  const [data, setData] = useState<OutcomeRatingsResponse | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    api
      .outcomeRatings()
      .then((d) => alive && setData(d))
      .catch((err) => onError(err instanceof ApiError ? err.message : 'Failed to load ratings.'))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [onError]);

  if (loading) return <div className="card muted">Loading outcome ratings…</div>;
  if (!data) return null;

  const bt = data.backtest;
  const beatsBaseline = bt.brier != null && bt.brier < bt.baseline_brier;

  return (
    <div className="stack">
      <div className="card">
        <div className="card-header">
          <div className="row" style={{ gap: '0.45rem' }}>
            <Trophy size={16} color="var(--accent-amber)" />
            <strong>Skill Ratings from Real Results</strong>
          </div>
          <span className="badge">{data.matches_used} recorded matches</span>
        </div>
        <p className="muted small" style={{ margin: 0 }}>
          Learned only from matches your community recorded (OpenSkill Plackett-Luce, round margin counts).
          Skill shown is the cautious estimate μ − 3σ, so it rises as the system gets confident. Players need{' '}
          {data.min_games_for_balancer}+ games before the balancer fully trusts their rating.
        </p>
      </div>

      <div className="card">
        <div className="card-header">
          <strong>How good are the predictions?</strong>
          {bt.matches_scored > 0 && (
            <span className={`badge ${beatsBaseline ? 'badge-ok' : 'badge-warn'}`}>
              {beatsBaseline ? 'Beats a coin flip' : 'Not better than a coin flip yet'}
            </span>
          )}
        </div>
        {bt.matches_scored === 0 ? (
          <p className="muted small" style={{ margin: 0 }}>
            Record a few match results to see an honest backtest (each match is predicted using only earlier matches).
          </p>
        ) : (
          <div className="stack" style={{ gap: '0.5rem' }}>
            <div className="row" style={{ gap: '1.25rem', flexWrap: 'wrap' }}>
              <span className="small">
                Brier <strong>{bt.brier}</strong> <span className="muted">(coin flip {bt.baseline_brier})</span>
              </span>
              <span className="small">
                Log loss <strong>{bt.log_loss}</strong> <span className="muted">(coin flip {bt.baseline_log_loss})</span>
              </span>
              <span className="small">
                Favourite won <strong>{pct(bt.accuracy)}</strong> of {bt.matches_scored} matches
              </span>
            </div>
            {bt.calibration.length > 0 && (
              <table className="small" style={{ width: '100%', borderCollapse: 'collapse' }}>
                <thead>
                  <tr className="muted">
                    <th style={{ textAlign: 'left' }}>Favourite's predicted chance</th>
                    <th>Matches</th>
                    <th>Avg predicted</th>
                    <th>Actually won</th>
                  </tr>
                </thead>
                <tbody>
                  {bt.calibration.map((c) => (
                    <tr key={c.bucket}>
                      <td>{c.bucket}</td>
                      <td style={{ textAlign: 'center' }}>{c.matches}</td>
                      <td style={{ textAlign: 'center' }}>{pct(c.mean_predicted)}</td>
                      <td style={{ textAlign: 'center' }}>{pct(c.favourite_win_rate)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <strong>Leaderboard</strong>
        </div>
        {data.players.length === 0 ? (
          <p className="muted small" style={{ margin: 0 }}>No rated players yet.</p>
        ) : (
          <div className="stack" style={{ gap: '0.35rem' }}>
            {data.players.map((p, idx) => (
              <div key={p.community_player_id} className="player-row">
                <div>
                  <strong>
                    #{idx + 1} {p.display_name}
                  </strong>
                  <div className="small muted">
                    {p.wins}W {p.losses}L{p.ties ? ` ${p.ties}T` : ''} • μ {p.mu} ± {p.sigma}
                  </div>
                </div>
                <div className="row" style={{ gap: '0.4rem' }}>
                  {p.provisional && <span className="badge badge-warn">Provisional</span>}
                  {p.recent_trend !== 0 &&
                    (p.recent_trend > 0 ? (
                      <TrendingUp size={15} color="var(--accent-green, #4ade80)" />
                    ) : (
                      <TrendingDown size={15} color="var(--accent-red, #f87171)" />
                    ))}
                  <span className="badge">{p.conservative_skill.toFixed(1)}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
