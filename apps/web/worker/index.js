const DATABASE_NAME = 'vylix-share-target';
const STORE_NAME = 'incoming-shares';
const SHARE_PATH = '/share-target/receive';
const MAX_FILE_SIZE = 50 * 1024 * 1024;

function isFile(value) {
  return value && typeof value === 'object' &&
    typeof value.name === 'string' &&
    typeof value.size === 'number';
}

function validateFiles(files) {
  if (files.length !== 1) return 'Share one PDF at a time.';

  const file = files[0];
  const isPdfName = file.name.toLowerCase().endsWith('.pdf');
  const hasPdfType = file.type === 'application/pdf';
  const hasGenericType = !file.type || file.type === 'application/octet-stream';

  if ((!hasPdfType && !isPdfName) || (!hasPdfType && !hasGenericType)) {
    return 'Only PDF files can be shared to Vylix.';
  }
  if (file.size === 0) return 'The shared PDF is empty.';
  if (file.size > MAX_FILE_SIZE) return 'The PDF exceeds the 50 MB upload limit.';
  return null;
}

function saveRecord(record) {
  return new Promise(function (resolve, reject) {
    const request = indexedDB.open(DATABASE_NAME, 1);
    request.onupgradeneeded = function () {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) {
        request.result.createObjectStore(STORE_NAME, { keyPath: 'id' });
      }
    };
    request.onerror = function () {
      reject(request.error || new Error('Could not open shared-file storage.'));
    };
    request.onsuccess = function () {
      const database = request.result;
      const transaction = database.transaction(STORE_NAME, 'readwrite');
      const store = transaction.objectStore(STORE_NAME);
      store.clear();
      store.put(record);
      transaction.oncomplete = function () {
        database.close();
        resolve();
      };
      transaction.onerror = function () {
        database.close();
        reject(transaction.error || new Error('Could not save the shared PDF.'));
      };
      transaction.onabort = function () {
        database.close();
        reject(transaction.error || new Error('Could not save the shared PDF.'));
      };
    };
  });
}

async function receiveSharedPdf(request) {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(16)))
    .map(function (value) {
      return value.toString(16).padStart(2, '0');
    })
    .join('');
  let record;
  try {
    const formData = await request.formData();
    const files = formData.getAll('files').filter(isFile);
    const error = validateFiles(files);
    record = {
      id: id,
      files: error ? [] : files,
      error: error || undefined,
      createdAt: Date.now()
    };
    await saveRecord(record);
  } catch (error) {
    return new Response('Vylix could not save this shared file on your device. Please open Vylix and try sharing it again.', {
      status: 503,
      headers: { 'Content-Type': 'text/plain; charset=utf-8' }
    });
  }

  return Response.redirect(new URL('/share-target/review/' + id, request.url), 303);
}

self.addEventListener('fetch', function (event) {
  const url = new URL(event.request.url);
  if (event.request.method === 'POST' && url.pathname === SHARE_PATH) {
    event.respondWith(receiveSharedPdf(event.request));
  }
});
