import React from 'react';
import type { DocumentCitation } from '@/lib/qa-cache';

interface SourceCitationsProps {
  citations?: DocumentCitation[];
}

export function SourceCitations({ citations = [] }: SourceCitationsProps) {
  if (citations.length === 0) return null;

  return (
    <div className="mt-2 border-t border-gray-200 pt-2 text-xs text-gray-600">
      <p className="mb-1 font-semibold">Sources</p>
      <ul className="space-y-1">
        {citations.map((citation, index) => (
          <li key={`${citation.document_id}-${citation.page_number ?? citation.chunk_index}-${index}`}>
            <p className="font-medium">
              {citation.source_name}
              {citation.page_number !== null
                ? ` · p. ${citation.page_number}`
                : ` · chunk ${citation.chunk_index + 1}`}
            </p>
            {citation.excerpt && <p className="line-clamp-2">{citation.excerpt}</p>}
          </li>
        ))}
      </ul>
    </div>
  );
}
