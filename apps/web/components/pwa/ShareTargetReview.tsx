'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';
import { useAuth } from '@/context/auth-context';
import { UploadMaterialModal } from '@/components/dashboard/UploadMaterialModal';
import {
  deleteSharedPdfRecord,
  normalizeSharedPdf,
  readSharedPdfRecord,
  validateSharedPdfFiles,
} from '@/lib/share-target';

interface ShareTargetReviewProps {
  shareId: string;
}

export function ShareTargetReview({ shareId }: ShareTargetReviewProps) {
  const router = useRouter();
  const { isAuthenticated, isLoading, promptLogin } = useAuth();
  const [file, setFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(true);
  const [showUpload, setShowUpload] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploaded, setUploaded] = useState(false);
  const initialFiles = useMemo(() => (file ? [file] : []), [file]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    readSharedPdfRecord(shareId)
      .then((storedRecord) => {
        if (!active) return;
        if (!storedRecord) {
          setError('The shared PDF is no longer available on this device. Please share it again.');
          return;
        }
        if (storedRecord.error) {
          setError(storedRecord.error);
          return;
        }
        const validationError = validateSharedPdfFiles(storedRecord.files);
        if (validationError) {
          setError(validationError);
          return;
        }
        setFile(normalizeSharedPdf(storedRecord.files[0]));
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(cause instanceof Error ? cause.message : 'Could not open the shared PDF.');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [shareId]);

  const discardShare = async () => {
    try {
      await deleteSharedPdfRecord(shareId);
      router.replace('/');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not remove the shared PDF.');
    }
  };

  const handleUploadSuccess = () => {
    setUploaded(true);
    void deleteSharedPdfRecord(shareId)
      .then(() => router.replace('/'))
      .catch(() => {
        setError('Upload completed, but the temporary shared copy could not be cleared from this device.');
      });
  };

  return (
    <main className="flex min-h-dvh items-center justify-center bg-gradient-to-br from-[#0B0E1A] via-[#101F3C] to-[#0E3A52] px-4 py-8 text-white">
      <section className="w-full max-w-lg rounded-2xl border border-white/10 bg-white/10 p-6 shadow-2xl backdrop-blur-xl sm:p-8">
        <p className="text-sm font-bold uppercase tracking-[0.2em] text-cyan-300">Vylix Share</p>
        <h1 className="mt-2 text-2xl font-black">Review shared PDF</h1>
        <p className="mt-2 text-sm leading-6 text-white/70">
          The file stays on this device until you choose to upload it. Uploading shares it with students in your department.
        </p>

        {loading ? (
          <p className="mt-6 text-sm text-white/70">Preparing your shared file…</p>
        ) : uploaded ? (
          <div className="mt-6 rounded-xl border border-emerald-300/30 bg-emerald-400/10 p-4">
            <p className="font-semibold text-emerald-200">Upload complete.</p>
            {error && <p className="mt-2 text-sm text-amber-100">{error}</p>}
            <Link href="/" className="mt-3 inline-block text-sm font-bold text-cyan-200 underline">
              Return to Vylix
            </Link>
          </div>
        ) : error ? (
          <div className="mt-6 rounded-xl border border-red-300/30 bg-red-400/10 p-4">
            <p className="text-sm leading-6 text-red-100">{error}</p>
            <button
              type="button"
              onClick={() => void discardShare()}
              className="mt-4 rounded-lg bg-white/10 px-4 py-2 text-sm font-bold hover:bg-white/20"
            >
              Close
            </button>
          </div>
        ) : file ? (
          <>
            <div className="mt-6 rounded-xl border border-white/10 bg-black/20 p-4">
              <p className="truncate font-semibold">{file.name}</p>
              <p className="mt-1 text-sm text-white/60">{(file.size / (1024 * 1024)).toFixed(1)} MB · PDF</p>
            </div>

            {isLoading ? (
              <p className="mt-5 text-sm text-white/70">Checking your sign-in…</p>
            ) : isAuthenticated ? (
              <button
                type="button"
                onClick={() => setShowUpload(true)}
                className="mt-6 w-full rounded-xl bg-gradient-to-r from-blue-500 to-cyan-400 px-4 py-3 font-bold text-slate-950"
              >
                Review upload details
              </button>
            ) : (
              <button
                type="button"
                onClick={() => promptLogin('upload your shared PDF')}
                className="mt-6 w-full rounded-xl bg-gradient-to-r from-blue-500 to-cyan-400 px-4 py-3 font-bold text-slate-950"
              >
                Sign in to continue
              </button>
            )}

            <button
              type="button"
              onClick={() => void discardShare()}
              className="mt-3 w-full rounded-xl border border-white/20 px-4 py-3 text-sm font-semibold text-white/80 hover:bg-white/10"
            >
              Discard shared file
            </button>
          </>
        ) : null}
      </section>

      {file && (
        <UploadMaterialModal
          isOpen={showUpload}
          initialFiles={initialFiles}
          onClose={() => setShowUpload(false)}
          onSuccess={handleUploadSuccess}
        />
      )}
    </main>
  );
}
