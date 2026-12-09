import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Dumbbell, Sprout, Target, ThumbsUp } from 'lucide-react';
import { api, ApiError } from '../api';
import type { GrowthReport, GrowthTrendPoint, Player } from '../types';

interface Props {
  players: Player[];
  onError: (msg: string) => void;
}

const TREND_METRICS: { key: string; label: string; lowerIsBetter?: boolean }[] = [
  { key: 'adr', label: 'ADR' },
  { key: 'kast', label: 'KAST %' },
  { key: 'untraded_death_pct', label: 'Untraded deaths %', lowerIsBetter: true },
  { key: 'opening_duel_win_pct', label: 'Opening duels won %' },
  { key: 'utility_damage_per_round', label: 'Utility dmg / round' },
];

const TAG_LABELS: Record<string, string> = {
  great_comms: 'Great comms',
  clutch_player: 'Clutch player',
  utility_master: 'Utility master',
  team_player: 'Team player',
  calm_leader: 'Calm leader',
  entry_fragger: 'Entry fragger',
};

function Sparkline({ points, metric, lowerIsBetter }: { points: GrowthTrendPoint[]; metric: string; lowerIsBetter?: boolean }) {
  const vals = points.map((p) => p[metric]).filter((v): v is number => typeof v === 'number');
  if (vals.length < 2) return <span className="small muted">Need 2+ demos</span>;
  const w = 140;
  const h = 32;
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const span = max - min || 1;
  const d = vals
    .map((v, i) => `${i === 0 ? 'M' : 'L'}${(i / (vals.length - 1)) * w},${h - ((v - min) / span) * (h - 4) - 2}`)
    .join(' ');
  const improving = lowerIsBetter ? vals[vals.length - 1] < vals[0] : vals[vals.length - 1] > vals[0];
  return (
    <svg width={w} height={h} role="img" aria-label={`${metric} trend`}>
      <path d={d} fill="none" stroke={improving ? 'var(--accent-green, #4ade80)' : 'var(--accent-amber, #fbbf24)'} strokeWidth={2} />
    </svg>
  );
}

export function GrowthView({ players, onError }: Props) {
  const active = players.filter((p) => !p.is_archived);
  const [cpId, setCpId] = useState<string>(active[0]?.id || '');
  const [report, setReport] = useState<GrowthReport | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!cpId) return;
    try {
      setReport(await api.growthReport(cpId));
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to load growth report.');
    }
  }, [cpId, onError]);

  useEffect(() => {
    load();
  }, [load]);

  const makePlan = async () => {
    setBusy(true);
    try {
      await api.createGrowthPlan(cpId);
      await load();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Could not create a plan.');
    } finally {
      setBusy(false);
    }
  };

  const diag = report?.diagnosis;
  const plan = report?.active_plan;

  return (
    <div className="stack">
      <div className="card">
        <div className="card-header">
          <div className="row" style={{ gap: '0.45rem' }}>
            <Sprout size={16} color="var(--accent-green, #4ade80)" />
            <strong>Player Growth</strong>
          </div>
          <select
            className="select"
            aria-label="Select player for growth report"
            value={cpId}
            onChange={(e) => setCpId(e.target.value)}
            style={{ maxWidth: 220 }}
          >
            {active.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}
              </option>
            ))}
          </select>
        </div>
        <p className="muted small" style={{ margin: 0 }}>
          Built only from demos of your community's matches. One focus at a time, free drills, and your next StackForge
          matches are the test. Compare yourself with your past self first.
        </p>
      </div>

      {diag && !diag.sample.gate_met && (
        <div className="card">
          <p className="small" style={{ margin: 0 }}>
            {diag.sample.rounds} of {diag.sample.min_rounds} rounds parsed so far. Upload a couple more match demos for{' '}
            {report?.display_name} to unlock a diagnosis.
          </p>
        </div>
      )}

      {diag && diag.sample.gate_met && (
        <div className="grid-2" style={{ gap: '0.85rem' }}>
          <div className="card">
            <div className="card-header">
              <strong>What to work on</strong>
              <span className="small muted">
                {diag.sample.demos} demos • {diag.sample.rounds} rounds
              </span>
            </div>
            {diag.findings.length === 0 ? (
              <p className="small muted" style={{ margin: 0 }}>Nothing clearly below the community right now.</p>
            ) : (
              <div className="stack" style={{ gap: '0.45rem' }}>
                {diag.findings.slice(0, 3).map((f, i) => (
                  <div key={f.key} className="player-row">
                    <div>
                      <strong>
                        {i === 0 ? 'Top focus: ' : ''}
                        {f.label}
                      </strong>
                      <div className="small muted">{f.text}</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="card">
            <div className="card-header">
              <strong>Strengths</strong>
            </div>
            {diag.strengths.length === 0 ? (
              <p className="small muted" style={{ margin: 0 }}>Keep playing; strengths show once you beat the community average.</p>
            ) : (
              <div className="stack" style={{ gap: '0.45rem' }}>
                {diag.strengths.map((s) => (
                  <div key={s.key} className="small">
                    <ThumbsUp size={13} /> <strong>{s.label}</strong> — {s.text}
                  </div>
                ))}
              </div>
            )}
            {report && report.commendations.length > 0 && (
              <div className="row" style={{ gap: '0.35rem', flexWrap: 'wrap', marginTop: '0.6rem' }}>
                {report.commendations.map((c) => (
                  <span key={c.tag} className="badge badge-ok">
                    {TAG_LABELS[c.tag] || c.tag} ×{c.count}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {diag?.sample.gate_met && (
        <div className="card">
          <div className="card-header">
            <div className="row" style={{ gap: '0.4rem' }}>
              <Target size={15} />
              <strong>This week's plan</strong>
            </div>
            {!plan && diag.findings.length > 0 && (
              <button className="btn btn-primary" disabled={busy} onClick={makePlan}>
                {busy ? 'Building…' : 'Build my plan'}
              </button>
            )}
          </div>
          {!plan ? (
            <p className="small muted" style={{ margin: 0 }}>No active plan.</p>
          ) : (
            <div className="stack" style={{ gap: '0.55rem' }}>
              <div>
                <strong>{plan.plan.title}</strong>
                <div className="small muted">{plan.plan.why}</div>
              </div>
              <div className="small">
                <strong>In matches:</strong> {plan.plan.process_goal}
              </div>
              <div className="small">
                <strong>Target:</strong> {plan.plan.measurable_target.metric} from {plan.plan.measurable_target.from} to{' '}
                {plan.plan.measurable_target.to} over your next {plan.plan.measurable_target.over_next_matches} matches.
                {plan.matches_since_start > 0 && (
                  <>
                    {' '}
                    Now {plan.current_value ?? '—'} after {plan.matches_since_start} match
                    {plan.matches_since_start === 1 ? '' : 'es'}
                    {plan.progress_to_target != null && ` (${Math.round(Math.max(0, plan.progress_to_target) * 100)}% of the way)`}.
                  </>
                )}
              </div>
              {plan.target_reached && (
                <div className="small" style={{ color: 'var(--accent-green, #4ade80)' }}>
                  <CheckCircle2 size={14} /> Target reached. Close this plan and build the next one.
                </div>
              )}
              <div className="stack" style={{ gap: '0.3rem' }}>
                <span className="small muted">
                  Practice: up to {plan.plan.daily_minutes_cap} min, {plan.plan.sessions_per_week}× a week
                </span>
                {plan.plan.drills.map((d) => (
                  <div key={d.name} className="small">
                    <Dumbbell size={13} /> <strong>{d.name}</strong> ({d.minutes} min, {d.where}) — {d.how}
                  </div>
                ))}
              </div>
              <div className="small">
                <strong>Demo review:</strong>
                <ul style={{ margin: '0.25rem 0 0 1rem', padding: 0 }}>
                  {plan.plan.demo_review_checklist.map((c) => (
                    <li key={c}>{c}</li>
                  ))}
                </ul>
              </div>
              <div className="small muted">{plan.plan.success_rule}</div>
              <div>
                <button
                  className="btn btn-xs"
                  onClick={async () => {
                    await api.completeGrowthPlan(plan.id).catch(() => onError('Could not close plan.'));
                    load();
                  }}
                >
                  Close plan
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {report && report.trends.length > 0 && (
        <div className="card">
          <div className="card-header">
            <strong>Your trend (oldest → newest)</strong>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: '0.75rem' }}>
            {TREND_METRICS.map((m) => (
              <div key={m.key}>
                <div className="small muted">{m.label}</div>
                <Sparkline points={report.trends} metric={m.key} lowerIsBetter={m.lowerIsBetter} />
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
