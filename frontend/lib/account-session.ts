export interface AccountSnapshot {
  userId: string | null
  generation: number
}

export class AccountScope {
  private userId: string | null = null
  private generation = 0

  change(userId: string | null): boolean {
    if (this.userId === userId) return false
    this.userId = userId
    this.generation += 1
    return true
  }

  snapshot(): AccountSnapshot {
    return { userId: this.userId, generation: this.generation }
  }

  isCurrent(snapshot: AccountSnapshot): boolean {
    return snapshot.userId === this.userId && snapshot.generation === this.generation
  }
}

export function threadStorageKey(userId: string): string {
  return `jarvis_thread_id:${userId}`
}

export async function restoreAccountThread(
  storage: Pick<Storage, 'getItem'>,
  userId: string,
  verify: (id: string) => Promise<boolean>,
): Promise<string | null> {
  const candidate = storage.getItem(threadStorageKey(userId)) || storage.getItem('jarvis_thread_id')
  if (!candidate || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(candidate)) return null
  return await verify(candidate) ? candidate : null
}
