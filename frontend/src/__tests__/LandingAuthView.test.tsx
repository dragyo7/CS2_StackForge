import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { LandingAuthView } from '../components/LandingAuthView';

describe('LandingAuthView', () => {
  it('renders bootstrap signup mode cleanly when hosted auth requires initial owner', () => {
    render(
      <LandingAuthView
        auth={{
          authenticated: false,
          mode: 'hosted_free',
          require_auth: true,
          bootstrap_needed: true,
          user: null,
        }}
        onAuthChanged={vi.fn()}
        onEnterApp={vi.fn()}
        onError={vi.fn()}
      />,
    );

    expect(screen.getByText(/Know who is playing/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Create Account$/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Open Match Room/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /^Login$/i }));
    expect(screen.getByRole('button', { name: /^Sign In$/i })).toBeInTheDocument();
  });

  it('allows entering Match Room in local dev host mode', () => {
    const onEnter = vi.fn();
    render(
      <LandingAuthView
        auth={{
          authenticated: false,
          mode: 'local_dev_host',
          require_auth: false,
          bootstrap_needed: false,
          user: null,
        }}
        onAuthChanged={vi.fn()}
        onEnterApp={onEnter}
        onError={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Open Match Room/i }));
    expect(onEnter).toHaveBeenCalledTimes(1);
  });
});
