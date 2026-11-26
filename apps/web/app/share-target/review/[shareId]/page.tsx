import { ShareTargetReview } from '@/components/pwa/ShareTargetReview';

export default function ShareTargetReviewPage({
  params,
}: {
  params: { shareId: string };
}) {
  return <ShareTargetReview shareId={params.shareId} />;
}
