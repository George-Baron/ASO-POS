/** Check a PIN against the server's roster hash, `pbkdf2_sha256$<iterations>$<salt>$<base64 key>` (Django format),
 *  with the browser's WebCrypto. Works offline. */
export async function pinMatches(pin: string, encoded: string): Promise<boolean> {
  const [algo, iterations, salt, b64] = encoded.split("$");
  if (algo !== "pbkdf2_sha256" || !iterations || !salt || !b64) return false;
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(pin), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: enc.encode(salt), iterations: Number(iterations) }, key, 256);
  const got = new Uint8Array(bits);
  const want = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  if (got.length !== want.length) return false;
  let diff = 0;
  for (let i = 0; i < got.length; i++) diff |= got[i] ^ want[i]; // constant time
  return diff === 0;
}
