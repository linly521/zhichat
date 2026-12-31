/** Keep this tab usable when browser storage is blocked, full, or disappears. */
export function createResilientStorage(
  getStorage: () => Storage | null | undefined,
  onFallback?: (error: unknown) => void,
): Storage {
  const memory = new Map<string, string>();
  let realStorage: Storage | null = null;
  let failed = false;

  function fallback(error: unknown) {
    if (failed) return;
    failed = true;
    realStorage = null;
    // A notification must not prevent the in-memory write from succeeding.
    try { onFallback?.(error); } catch { /* Storage remains available. */ }
  }

  function refreshKeys() {
    if (!realStorage) return;
    try {
      const current = new Set<string>();
      const length = realStorage.length;
      for (let index = 0; index < length; index++) {
        const key = realStorage.key(index);
        if (key === null) continue;
        current.add(key);
        const value = realStorage.getItem(key);
        if (value !== null) memory.set(key, value);
      }
      for (const key of Array.from(memory.keys())) {
        if (!current.has(key)) memory.delete(key);
      }
    } catch (error) { fallback(error); }
  }

  try {
    realStorage = getStorage() || null;
    if (!realStorage) fallback(new Error("Browser storage is unavailable."));
    else refreshKeys();
  } catch (error) { fallback(error); }

  return {
    get length() { refreshKeys(); return memory.size; },
    key(index: number) {
      refreshKeys();
      return Array.from(memory.keys())[index] ?? null;
    },
    getItem(key: string) {
      key = String(key);
      if (realStorage) {
        try {
          const value = realStorage.getItem(key);
          if (value === null) memory.delete(key);
          else memory.set(key, value);
          return value;
        } catch (error) { fallback(error); }
      }
      return memory.get(key) ?? null;
    },
    setItem(key: string, value: string) {
      key = String(key);
      value = String(value);
      memory.set(key, value);
      try { realStorage?.setItem(key, value); } catch (error) { fallback(error); }
    },
    removeItem(key: string) {
      key = String(key);
      memory.delete(key);
      try { realStorage?.removeItem(key); } catch (error) { fallback(error); }
    },
    clear() {
      memory.clear();
      try { realStorage?.clear(); } catch (error) { fallback(error); }
    },
  };
}
