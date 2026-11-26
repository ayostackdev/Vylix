import { authFetchRaw } from '@/lib/auth-fetch';
import { fetchApi } from '@/lib/api-request';

export interface CoursePackCourse {
  id: string;
  code: string;
  title: string;
  level: number;
}

export interface CoursePackMaterial {
  id: string;
  file_name: string;
  file_size: number;
  topic_title: string;
}

export interface CoursePackSummary {
  id: string;
  course_id: string;
  course_code: string;
  course_title: string;
  title: string;
  description: string | null;
  item_count: number;
  created_at: string;
  claimed_at?: string | null;
}

export interface CoursePackDetail extends CoursePackSummary {
  items: CoursePackMaterial[];
  claimed: boolean;
}

export async function fetchCoursePack(packId: string): Promise<CoursePackDetail> {
  const response = await fetchApi(`/api/v1/course-packs/${encodeURIComponent(packId)}`);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || 'Could not load this course pack.');
  }
  return response.json();
}

export async function claimCoursePack(packId: string): Promise<void> {
  const response = await authFetchRaw(
    `/api/v1/course-packs/${encodeURIComponent(packId)}/claim`,
    { method: 'POST' },
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || 'Could not add this pack to your vault.');
  }
}
