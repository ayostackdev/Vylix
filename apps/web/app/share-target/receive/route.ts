export async function POST(): Promise<Response> {
  return new Response(
    'Vylix could not receive this share. Open the installed Vylix app and try sharing the PDF again.',
    {
      status: 503,
      headers: { 'Content-Type': 'text/plain; charset=utf-8' },
    },
  );
}
