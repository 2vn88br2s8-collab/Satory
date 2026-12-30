export interface OverpassResponseCacheOptions {
  ttlMs?: number;
  maxEntries?: number;
  maxBytes?: number;
}

interface CacheEntry<T> {
  value: T;
  expiresAt: number;
  byteSize: number;
}

/**
 * Small process-local/browser-memory cache for successful Overpass responses.
 * Entries are never persisted to disk and are bounded by both count and bytes.
 */
export class OverpassResponseCache<T> {
  private readonly ttlMs: number;
  private readonly maxEntries: number;
  private readonly maxBytes: number;
  private readonly entries = new Map<string, CacheEntry<T>>();
  private totalBytes = 0;

  constructor(options: OverpassResponseCacheOptions = {}) {
    this.ttlMs = options.ttlMs ?? 5 * 60 * 1000;
    this.maxEntries = options.maxEntries ?? 8;
    this.maxBytes = options.maxBytes ?? 16 * 1024 * 1024;
    if (this.ttlMs <= 0 || this.maxEntries < 1 || this.maxBytes < 1) {
      throw new RangeError("Overpass cache limits must be positive");
    }
  }

  get(key: string, now = Date.now()): T | undefined {
    const entry = this.entries.get(key);
    if (!entry) return undefined;
    if (entry.expiresAt <= now) {
      this.delete(key);
      return undefined;
    }
    this.entries.delete(key);
    this.entries.set(key, entry);
    return entry.value;
  }

  set(key: string, value: T, byteSize: number, now = Date.now()): void {
    if (!key || !Number.isFinite(byteSize) || byteSize <= 0 || byteSize > this.maxBytes) {
      return;
    }
    this.delete(key);
    while (
      this.entries.size >= this.maxEntries ||
      this.totalBytes + byteSize > this.maxBytes
    ) {
      const oldest = this.entries.keys().next().value as string | undefined;
      if (oldest === undefined) break;
      this.delete(oldest);
    }
    this.entries.set(key, {
      value,
      byteSize,
      expiresAt: now + this.ttlMs,
    });
    this.totalBytes += byteSize;
  }

  clear(): void {
    this.entries.clear();
    this.totalBytes = 0;
  }

  private delete(key: string): void {
    const entry = this.entries.get(key);
    if (!entry) return;
    this.entries.delete(key);
    this.totalBytes -= entry.byteSize;
  }
}
