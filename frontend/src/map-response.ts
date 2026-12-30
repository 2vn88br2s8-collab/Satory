const MAX_MAP_RESPONSE_BYTES = 8 * 1024 * 1024;

export async function readMapPayload<T>(
  response: Response,
  signal: AbortSignal,
): Promise<T | null> {
  if (signal.aborted) return null;
  const declaredLength = Number(response.headers.get("content-length") ?? 0);
  if (Number.isFinite(declaredLength) && declaredLength > MAX_MAP_RESPONSE_BYTES) {
    throw new Error("Map API response exceeds the 8 MiB limit.");
  }
  if (!response.body) throw new Error("Map API returned an empty response.");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_MAP_RESPONSE_BYTES) {
        await reader.cancel("Response size limit exceeded");
        throw new Error("Map API response exceeds the 8 MiB limit.");
      }
      chunks.push(value);
    }
  } catch (error) {
    if (signal.aborted) return null;
    throw error;
  } finally {
    reader.releaseLock();
  }
  if (signal.aborted) return null;
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    return JSON.parse(new TextDecoder().decode(bytes)) as T;
  } catch {
    throw new Error("Map API returned invalid JSON.");
  }
}
