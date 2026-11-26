import {
  MAX_SHARED_PDF_SIZE,
  normalizeSharedPdf,
  validateSharedPdfFiles,
} from '@/lib/share-target';

describe('shared PDF validation', () => {
  it('accepts a PDF and normalizes a generic Android MIME type', () => {
    const sharedFile = new File(['pdf data'], 'lecture-notes.pdf', {
      type: 'application/octet-stream',
    });

    expect(validateSharedPdfFiles([sharedFile])).toBeNull();
    expect(normalizeSharedPdf(sharedFile).type).toBe('application/pdf');
  });

  it('rejects non-PDF files and multiple shared files', () => {
    const image = new File(['image data'], 'photo.png', { type: 'image/png' });
    const pdf = new File(['pdf data'], 'notes.pdf', { type: 'application/pdf' });

    expect(validateSharedPdfFiles([image])).toBe('Only PDF files can be shared to Vylix.');
    expect(validateSharedPdfFiles([pdf, pdf])).toBe('Share one PDF at a time.');
  });

  it('rejects empty files and PDFs over the upload limit', () => {
    const emptyPdf = new File([], 'empty.pdf', { type: 'application/pdf' });
    const oversizedPdf = new File(['pdf data'], 'large.pdf', { type: 'application/pdf' });
    Object.defineProperty(oversizedPdf, 'size', { value: MAX_SHARED_PDF_SIZE + 1 });

    expect(validateSharedPdfFiles([emptyPdf])).toBe('The shared PDF is empty.');
    expect(validateSharedPdfFiles([oversizedPdf])).toBe('The PDF exceeds the 50 MB upload limit.');
  });
});
