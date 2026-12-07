import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Quantity } from './Quantity';

describe('Quantity', () => {
  it('shows the exact value with its unit', () => {
    render(<Quantity value="12.5000" uom="EA" />);
    expect(screen.getByText('12.5')).toBeInTheDocument();
    expect(screen.getByText('EA')).toBeInTheDocument();
  });

  it('shows an em dash rather than a guessed zero', () => {
    render(<Quantity value={null} />);
    expect(screen.getByText('—')).toBeInTheDocument();
  });
});
