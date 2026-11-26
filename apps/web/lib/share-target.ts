export const MAX_SHARED_PDF_SIZE = 50 * 1024 * 1024;

const DATABASE_NAME = 'vylix-share-target';
const STORE_NAME = 'incoming-shares';

export interface SharedPdfRecord {
  id: string;
  files: File[];
  error?: string;
  createdAt: number;
}

export function validateSharedPdfFiles(files: File[]): string | null {
  if (files.length !== 1) {
    return 'Share one PDF at a time.';
  }

  const [file] = files;
  const isPdfName = file.name.toLowerCase().endsWith('.pdf');
  const hasPdfType = file.type === 'application/pdf';
  const hasGenericType = !file.type || file.type === 'application/octet-stream';

  if ((!hasPdfType && !isPdfName) || (!hasPdfType && !hasGenericType)) {
    return 'Only PDF files can be shared to Vylix.';
  }
  if (file.size === 0) {
    return 'The shared PDF is empty.';
  }
  if (file.size > MAX_SHARED_PDF_SIZE) {
    return 'The PDF exceeds the 50 MB upload limit.';
  }
  return null;
}

export function normalizeSharedPdf(file: File): File {
  if (file.type === 'application/pdf') return file;
  return new File([file], file.name, {
    type: 'application/pdf',
    lastModified: file.lastModified,
  });
}

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE_NAME, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) {
        request.result.createObjectStore(STORE_NAME, { keyPath: 'id' });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error('Could not open shared-file storage.'));
  });
}

export async function readSharedPdfRecord(id: string): Promise<SharedPdfRecord | null> {
  const database = await openDatabase();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, 'readonly');
    const request = transaction.objectStore(STORE_NAME).get(id);
    request.onsuccess = () => {
      database.close();
      resolve((request.result as SharedPdfRecord | undefined) ?? null);
    };
    request.onerror = () => {
      database.close();
      reject(request.error ?? new Error('Could not read the shared PDF.'));
    };
  });
}

export async function deleteSharedPdfRecord(id: string): Promise<void> {
  const database = await openDatabase();
  await new Promise<void>((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, 'readwrite');
    transaction.objectStore(STORE_NAME).delete(id);
    transaction.oncomplete = () => {
      database.close();
      resolve();
    };
    transaction.onerror = () => {
      database.close();
      reject(transaction.error ?? new Error('Could not remove the shared PDF.'));
    };
    transaction.onabort = () => {
      database.close();
      reject(transaction.error ?? new Error('Could not remove the shared PDF.'));
    };
  });
}
