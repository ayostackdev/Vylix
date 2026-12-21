import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { GroundedAnswer } from '@/components/chat/GroundedAnswer';

describe('GroundedAnswer', () => {
  it('opens the exact source block when an inline line citation is selected', () => {
    render(
      <GroundedAnswer
        answer="The notes define force as a push or pull [L1]."
        status="answered"
        lineSources={{
          L1: {
            doc_id: 'doc-1',
            page_start: 4,
            section_path: '1 Mechanics',
            text: 'Force is a push or pull.',
          },
        }}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Show evidence L1' }));

    expect(screen.getByText('L1 · p. 4 · 1 Mechanics')).toBeTruthy();
    expect(screen.getByText('Force is a push or pull.')).toBeTruthy();
  });

  it('labels abstentions and explains the missing information', () => {
    render(
      <GroundedAnswer
        answer="I could not find this in the document."
        status="insufficient_evidence"
        missingInfo="The document does not state the date."
      />,
    );

    expect(screen.getByText('Insufficient document evidence')).toBeTruthy();
    expect(screen.getByText('The document does not state the date.')).toBeTruthy();
  });
});
