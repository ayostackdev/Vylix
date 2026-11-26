'use client';

import Link from 'next/link';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  createAdminCoursePack,
  fetchAdminCoursePacks,
  fetchAdminPackCourses,
  fetchAdminPackMaterials,
} from '@/lib/admin-api';

export default function AdminCoursePacksPage() {
  const queryClient = useQueryClient();
  const [searchInput, setSearchInput] = useState('');
  const [courseSearch, setCourseSearch] = useState('');
  const [courseId, setCourseId] = useState('');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [copiedPackId, setCopiedPackId] = useState<string | null>(null);

  const coursesQuery = useQuery({
    queryKey: ['admin-pack-courses', courseSearch],
    queryFn: () => fetchAdminPackCourses(courseSearch),
  });
  const materialsQuery = useQuery({
    queryKey: ['admin-pack-materials', courseId],
    queryFn: () => fetchAdminPackMaterials(courseId),
    enabled: Boolean(courseId),
  });
  const packsQuery = useQuery({
    queryKey: ['admin-course-packs'],
    queryFn: fetchAdminCoursePacks,
  });

  const createMutation = useMutation({
    mutationFn: createAdminCoursePack,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['admin-course-packs'] });
      setTitle('');
      setDescription('');
      setSelectedIds([]);
    },
  });

  const courses = coursesQuery.data ?? [];
  const materials = materialsQuery.data ?? [];

  const toggleMaterial = (materialId: string) => {
    setSelectedIds((current) => current.includes(materialId)
      ? current.filter((id) => id !== materialId)
      : [...current, materialId]);
  };

  const createPack = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!courseId || selectedIds.length === 0) return;
    createMutation.mutate({
      course_id: courseId,
      title,
      description,
      material_ids: selectedIds,
    });
  };

  const copyPackLink = async (packId: string) => {
    const url = `${window.location.origin}/course-packs/${packId}`;
    try {
      await navigator.clipboard.writeText(url);
      setCopiedPackId(packId);
      window.setTimeout(() => setCopiedPackId(null), 2000);
    } catch {
      setCopiedPackId(null);
    }
  };

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Course Packs</h1>
        <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
          Group completed, shared PDFs into one link students can preview and claim.
        </p>
      </header>

      <section className="rounded-xl border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900">
        <h2 className="mb-4 text-lg font-semibold text-gray-900 dark:text-white">Create a pack</h2>
        <div className="mb-5 flex flex-wrap gap-2">
          <input
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') setCourseSearch(searchInput.trim());
            }}
            placeholder="Search course code or title"
            className="min-w-0 flex-1 rounded-lg border border-gray-300 px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-950 dark:text-white"
          />
          <button
            type="button"
            onClick={() => setCourseSearch(searchInput.trim())}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
          >
            Find courses
          </button>
        </div>

        {coursesQuery.error && (
          <p role="alert" className="mb-4 text-sm text-red-600">
            {coursesQuery.error.message}
          </p>
        )}

        <label className="mb-5 block text-sm font-medium text-gray-700 dark:text-gray-300">
          Course
          <select
            value={courseId}
            onChange={(event) => {
              setCourseId(event.target.value);
              setSelectedIds([]);
            }}
            className="mt-1 block w-full rounded-lg border border-gray-300 bg-white px-3 py-2 dark:border-gray-700 dark:bg-gray-950 dark:text-white"
          >
            <option value="">Select a course</option>
            {courses.map((course) => (
              <option key={course.id} value={course.id}>
                {course.code} — {course.title} ({course.level})
              </option>
            ))}
          </select>
        </label>

        {courseId && (
          <form onSubmit={createPack} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block text-sm font-medium text-gray-700 dark:text-gray-300">
                Pack title
                <input
                  required
                  minLength={3}
                  maxLength={120}
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="e.g. 200 Level First Semester Handouts"
                  className="mt-1 block w-full rounded-lg border border-gray-300 px-3 py-2 dark:border-gray-700 dark:bg-gray-950 dark:text-white"
                />
              </label>
              <label className="block text-sm font-medium text-gray-700 dark:text-gray-300">
                Description (optional)
                <input
                  maxLength={500}
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="What is included?"
                  className="mt-1 block w-full rounded-lg border border-gray-300 px-3 py-2 dark:border-gray-700 dark:bg-gray-950 dark:text-white"
                />
              </label>
            </div>

            <div>
              <div className="mb-2 flex items-center justify-between gap-3">
                <h3 className="text-sm font-semibold text-gray-800 dark:text-gray-200">
                  Available PDFs
                </h3>
                <span className="text-xs text-gray-500">
                  {selectedIds.length} selected
                </span>
              </div>
              {materialsQuery.isLoading ? (
                <p className="py-5 text-sm text-gray-500">Loading materials...</p>
              ) : materialsQuery.error ? (
                <p role="alert" className="py-5 text-sm text-red-600">
                  {materialsQuery.error.message}
                </p>
              ) : materials.length === 0 ? (
                <p className="py-5 text-sm text-gray-500">
                  No completed, shared PDFs are available for this course yet.
                </p>
              ) : (
                <div className="max-h-72 overflow-y-auto rounded-lg border border-gray-200 dark:border-gray-800">
                  {materials.map((material) => (
                    <label
                      key={material.id}
                      className="flex cursor-pointer items-start gap-3 border-b border-gray-100 p-3 last:border-b-0 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800/50"
                    >
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(material.id)}
                        onChange={() => toggleMaterial(material.id)}
                        className="mt-1 accent-indigo-600"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-gray-900 dark:text-white">
                          {material.file_name}
                        </span>
                        <span className="block text-xs text-gray-500">
                          {material.topic_title} · {(material.file_size / (1024 * 1024)).toFixed(1)} MB
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </div>

            {createMutation.error && (
              <p role="alert" className="text-sm text-red-600">
                {createMutation.error.message}
              </p>
            )}
            <button
              type="submit"
              disabled={
                createMutation.isPending ||
                !title.trim() ||
                selectedIds.length === 0 ||
                materialsQuery.isLoading
              }
              className="rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {createMutation.isPending ? 'Creating...' : 'Create and publish pack'}
            </button>
          </form>
        )}
      </section>

      <section className="rounded-xl border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900">
        <h2 className="mb-4 text-lg font-semibold text-gray-900 dark:text-white">Published packs</h2>
        {packsQuery.error && (
          <p role="alert" className="mb-4 text-sm text-red-600">
            {packsQuery.error.message}
          </p>
        )}
        {packsQuery.isLoading ? (
          <p className="text-sm text-gray-500">Loading packs...</p>
        ) : !packsQuery.data?.length ? (
          <p className="text-sm text-gray-500">No packs have been published yet.</p>
        ) : (
          <ul className="divide-y divide-gray-100 dark:divide-gray-800">
            {packsQuery.data.map((pack) => (
              <li key={pack.id} className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <p className="font-semibold text-gray-900 dark:text-white">{pack.title}</p>
                  <p className="text-sm text-gray-500">
                    {pack.course_code} · {pack.item_count} PDFs
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Link
                    href={{ pathname: '/course-packs/[packId]', query: { packId: pack.id } }}
                    target="_blank"
                    className="rounded-lg border border-gray-300 px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
                  >
                    Preview
                  </Link>
                  <button
                    type="button"
                    onClick={() => void copyPackLink(pack.id)}
                    className="rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-700"
                  >
                    {copiedPackId === pack.id ? 'Copied' : 'Copy share link'}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
