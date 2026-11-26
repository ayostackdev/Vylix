import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { SourceCitations } from '@/components/chat/SourceCitations';

describe('SourceCitations', () => {
  it('renders page references and their evidence excerpts', () => {
    render(
      <SourceCitations
        citations={[
          {
            document_id: 'doc-1',
            source_name: 'notes.pdf',
            page_number: 4,
            chunk_index: 2,
            excerpt: 'A supported statement from the document.',
          },
        ]}
      />,
    );

    expect(screen.getByText('notes.pdf · p. 4')).toBeTruthy();
    expect(screen.getByText('A supported statement from the document.')).toBeTruthy();
  });

  it('renders no source block when citations are missing', () => {
    const { container } = render(<SourceCitations />);
    expect(container.firstChild).toBeNull();
  });
});
