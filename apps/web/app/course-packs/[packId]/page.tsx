'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useEffect, useState } from 'react';

import { useAuth } from '@/context/auth-context';
import { claimCoursePack, fetchCoursePack, type CoursePackDetail } from '@/lib/course-packs';
import { openMaterialPdf } from '@/lib/pdf-cache';

export default function CoursePackPage() {
  const { packId } = useParams<{ packId: string }>();
  const { isAuthenticated, promptLogin } = useAuth();
  const [pack, setPack] = useState<CoursePackDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [claiming, setClaiming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [viewer, setViewer] = useState<{ url: string; title: string } | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    fetchCoursePack(packId)
      .then((result) => {
        if (active) setPack(result);
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(cause instanceof Error ? cause.message : 'Could not load this course pack.');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [packId]);

  const handleClaim = async () => {
    if (!isAuthenticated) {
      promptLogin('claim this course pack');
      return;
    }
    setClaiming(true);
    setError(null);
    try {
      await claimCoursePack(packId);
      setPack((current) => current ? { ...current, claimed: true } : current);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not add this pack to your vault.');
    } finally {
      setClaiming(false);
    }
  };

  const handleRead = async (itemId: string, title: string) => {
    setError(null);
    try {
      const url = await openMaterialPdf(itemId);
      setViewer({ url, title });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not open this PDF.');
    }
  };

  return (
    <main className="min-h-dvh bg-slate-50 px-4 py-8 dark:bg-gray-950 sm:px-6">
      <div className="mx-auto max-w-3xl">
        <Link href="/" className="text-sm font-medium text-indigo-600 hover:text-indigo-700">
          ← Vylix Academic Hub
        </Link>

        {loading ? (
          <p className="py-16 text-center text-sm text-gray-500">Loading course pack...</p>
        ) : error && !pack ? (
          <div role="alert" className="mt-8 rounded-xl border border-red-200 bg-red-50 p-5 text-sm text-red-700">
            {error}
          </div>
        ) : pack ? (
          <>
            <header className="mt-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-gray-800 dark:bg-gray-900">
              <p className="text-xs font-semibold uppercase tracking-wide text-indigo-600">
                {pack.course_code} · {pack.course_title}
              </p>
              <h1 className="mt-2 text-2xl font-bold text-gray-900 dark:text-white">{pack.title}</h1>
              {pack.description && (
                <p className="mt-2 text-sm text-gray-600 dark:text-gray-300">{pack.description}</p>
              )}
              <p className="mt-3 text-xs text-gray-500">
                {pack.items.length} shared PDF{pack.items.length === 1 ? '' : 's'} · Preview without signing in
              </p>
              <div className="mt-5">
                {pack.claimed ? (
                  <p className="text-sm font-semibold text-emerald-700 dark:text-emerald-400">
                    This pack is saved in your vault.
                  </p>
                ) : (
                  <button
                    type="button"
                    onClick={() => void handleClaim()}
                    disabled={claiming || pack.items.length === 0}
                    className="rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {claiming ? 'Adding pack...' : 'Claim pack'}
                  </button>
                )}
              </div>
            </header>

            {error && (
              <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">
                {error}
              </p>
            )}

            <section className="mt-6 space-y-3">
              {pack.items.map((item, index) => (
                <article
                  key={item.id}
                  className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-4 dark:border-gray-800 dark:bg-gray-900 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0">
                    <p className="text-xs font-medium text-gray-400">Handout {index + 1}</p>
                    <h2 className="truncate font-semibold text-gray-900 dark:text-white">{item.file_name}</h2>
                    <p className="text-xs text-gray-500">
                      {item.topic_title} · {(item.file_size / (1024 * 1024)).toFixed(1)} MB
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleRead(item.id, item.file_name)}
                    className="shrink-0 rounded-lg border border-indigo-200 px-4 py-2 text-sm font-semibold text-indigo-700 hover:bg-indigo-50 dark:border-indigo-900 dark:text-indigo-300 dark:hover:bg-indigo-950"
                  >
                    Read PDF
                  </button>
                </article>
              ))}
              {pack.items.length === 0 && (
                <p className="rounded-xl border border-slate-200 bg-white p-5 text-sm text-gray-500 dark:border-gray-800 dark:bg-gray-900">
                  This pack has no currently available PDFs.
                </p>
              )}
            </section>
          </>
        ) : null}
      </div>

      {viewer && (
        <div className="fixed inset-0 z-50 flex flex-col bg-black/90">
          <div className="flex items-center justify-between gap-3 bg-black/80 px-4 py-3">
            <p className="min-w-0 truncate text-sm font-semibold text-white">{viewer.title}</p>
            <button
              type="button"
              onClick={() => setViewer(null)}
              className="rounded-full bg-white/10 px-4 py-1.5 text-sm font-bold text-white hover:bg-white/20"
            >
              Close
            </button>
          </div>
          <embed src={viewer.url} type="application/pdf" className="min-h-0 flex-1 w-full" />
        </div>
      )}
    </main>
  );
}
