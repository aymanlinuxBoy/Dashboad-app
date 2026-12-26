import { useQuery } from '@tanstack/react-query'
import { getJson, type DataSource } from '../api'

export function useDataSources() {
  return useQuery({
    queryKey: ['datasources'],
    queryFn: () => getJson<{ sources: DataSource[] }>('/api/datasources'),
  })
}
