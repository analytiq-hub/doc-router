'use client';

import UploadPageClient from '@/pages/teams/upload-client';
import { useRouteParams } from '@/utils/useRouteParams';

export default function TeamUploadPage(props: { params: Promise<{ teamId: string }> }) {
  const { teamId } = useRouteParams(props);
  return <UploadPageClient teamId={teamId} />;
}
