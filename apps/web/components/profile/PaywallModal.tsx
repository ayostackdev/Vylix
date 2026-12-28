'use client';

import { useEffect } from 'react';
import { useAiTokens } from '@/queries/use-ai-tokens';

interface PaywallModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export function PaywallModal({ isOpen, onClose }: PaywallModalProps) {
  const { data: tokens, refetch } = useAiTokens();

  useEffect(() => {
    if (isOpen) refetch();
  }, [isOpen, refetch]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center p-4">
      <button
        type="button"
        className="absolute inset-0 bg-black/50 backdrop-blur-sm"
        onClick={onClose}
        aria-label="Close message"
      />
      <div role="dialog" aria-modal="true" aria-labelledby="free-limit-title" className="relative w-full max-w-sm rounded-2xl border border-gray-100 bg-white p-6 text-center shadow-2xl">
        <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-50 text-2xl" aria-hidden="true">✨</div>
        <h2 id="free-limit-title" className="text-lg font-bold text-gray-900">You&apos;ve reached today&apos;s free AI limit</h2>
        <p className="mt-2 text-sm text-gray-500">
          Your free AI queries refresh daily. You can keep using your other study tools in the meantime.
        </p>
        {typeof tokens?.remaining === 'number' && tokens.remaining > 0 && (
          <p className="mt-2 text-xs text-gray-400">{tokens.remaining} free queries remain.</p>
        )}
        <button onClick={onClose} className="mt-5 w-full rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-700">
          Got it
        </button>
      </div>
    </div>
  );
}
