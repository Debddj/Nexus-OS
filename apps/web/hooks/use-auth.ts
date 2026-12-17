'use client'

import { useAuthStore } from '@/stores'

/**
 * Access Nexus OS authentication state and actions.
 */
export function useAuth() {
  return useAuthStore()
}
