import { useEffect, useMemo } from 'react'
import { skipToken, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { getJson, type Cluster, type NamespaceResponse } from '../api'
import type { Collection, Resource } from './resourceModel'

type Catalog = { resources: Collection[]; partial: boolean }
type Page = { items: Resource[]; next: string }

export function useResourceCatalog(cluster: Cluster) {
  return useQuery({
    queryKey: ['resource-catalog', cluster],
    queryFn: ({ signal }) => getJson<Catalog>('/api/resources', { cluster }, signal),
    staleTime: 60_000,
    refetchInterval: 60_000,
  })
}

export function useNamespaces(cluster: Cluster) {
  return useQuery({
    queryKey: ['namespaces', cluster],
    queryFn: ({ signal }) => getJson<NamespaceResponse>('/api/namespaces', { cluster }, signal),
    staleTime: 30_000,
  })
}

// The browser and the Deployment inspector share the same paged collection cache.
export function useResourceList(
  cluster: Cluster, resource: string | undefined, namespace: string, options: { retry?: boolean } = {},
) {
  const query = useInfiniteQuery({
    queryKey: ['resources', cluster, resource, namespace],
    initialPageParam: '',
    queryFn: resource ? ({ pageParam, signal }) =>
      getJson<Page>('/api/resources', { cluster, resource, namespace, cursor: pageParam }, signal) : skipToken,
    getNextPageParam: page => page.next || undefined,
    staleTime: 10_000,
    ...options,
  })
  // Expose the first page immediately. Continue in cursor order for full-list search and ownership.
  // If a page fails, wait for a refresh from page one instead of looping on an expired cursor.
  const { fetchNextPage, hasNextPage, isFetching, isError, data } = query
  useEffect(() => {
    if (hasNextPage && !isFetching && !isError) void fetchNextPage({ cancelRefetch: false })
  }, [hasNextPage, isFetching, isError, fetchNextPage, data])

  const items = useMemo(() => data?.pages.flatMap(page => page.items), [data])
  return { ...query, data: items, complete: query.isSuccess && !hasNextPage }
}
