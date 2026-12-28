import { redirect } from 'next/navigation';

// Pricing is intentionally unavailable while Vylix launches as a free app.
export default function PricingPage() {
  redirect('/');
}
