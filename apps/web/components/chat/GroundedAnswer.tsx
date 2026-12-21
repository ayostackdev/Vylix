'use client';

import React, { useState } from 'react';
import type { DocumentChatResult } from '@/lib/qa-cache';

interface GroundedAnswerProps {
  answer: string;
  status?: DocumentChatResult['status'];
  missingInfo?: string | null;
  lineSources?: DocumentChatResult['line_sources'];
}

const CITATION_PATTERN = /(\[(?:L\d+)(?:\s*,\s*L\d+)*\])/g;
const CITATION_LINE_PATTERN = /^L\d+$/;

export function GroundedAnswer({
  answer,
  status,
  missingInfo,
  lineSources = {},
}: GroundedAnswerProps) {
  const [selectedLine, setSelectedLine] = useState<string | null>(null);
  const selectedSource = selectedLine ? lineSources[selectedLine] : undefined;
  const parts = answer.split(CITATION_PATTERN);

  return (
    <div>
      {status === 'insufficient_evidence' && (
        <p className="mb-1 text-xs font-semibold text-amber-700">
          Insufficient document evidence
        </p>
      )}
      <div className="whitespace-pre-wrap">
        {parts.map((part, index) => {
          if (!part.startsWith('[') || !part.endsWith(']')) {
            return <span key={index}>{part}</span>;
          }

          const lineIds = part
            .slice(1, -1)
            .split(',')
            .map((lineId) => lineId.trim());
          if (!lineIds.every((lineId) => CITATION_LINE_PATTERN.test(lineId))) {
            return <span key={index}>{part}</span>;
          }

          return (
            <span key={index}>
              [
              {lineIds.map((lineId, lineIndex) => (
                <span key={lineId}>
                  {lineIndex > 0 ? ', ' : ''}
                  <button
                    type="button"
                    className="font-semibold text-blue-700 underline decoration-dotted underline-offset-2 hover:text-blue-900"
                    aria-label={`Show evidence ${lineId}`}
                    onClick={() =>
                      setSelectedLine((current) =>
                        current === lineId ? null : lineId,
                      )
                    }
                  >
                    {lineId}
                  </button>
                </span>
              ))}
              ]
            </span>
          );
        })}
      </div>
      {status === 'insufficient_evidence' && missingInfo && (
        <p className="mt-2 text-xs text-amber-800">{missingInfo}</p>
      )}
      {selectedLine && selectedSource && (
        <blockquote
          className="mt-2 rounded-md border-l-2 border-blue-500 bg-blue-50 p-2 text-xs text-gray-700"
          aria-live="polite"
        >
          <p className="mb-1 font-semibold">
            {selectedLine}
            {selectedSource.page_start !== null
              ? ` · p. ${selectedSource.page_start}`
              : ''}
            {selectedSource.section_path
              ? ` · ${selectedSource.section_path}`
              : ''}
          </p>
          <p className="whitespace-pre-wrap">{selectedSource.text}</p>
        </blockquote>
      )}
    </div>
  );
}
