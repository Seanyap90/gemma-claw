/* Synchronous SHA-256 over a UTF-8 string (P3-2b, NITRO-CKO-BACKLOG.md).

   WHY THIS EXISTS INSTEAD OF crypto.subtle. `crypto.subtle` is only defined in
   a secure context. This app is served by `vite preview --host` (package.json)
   and reached over Tailscale -- `http://100.x.y.z:4173` -- which is not one.
   `localhost` IS a secure context, so a WebCrypto implementation would pass
   every dev run and every vitest run and be `undefined` on the only deployment
   that exists.

   That failure would also be silent and permanent rather than loud. genHash's
   absence is not "no hash yet"; I-NC18 fixes it as "this block was never
   generated, and is never replaced by regeneration under any confirmation
   path". A hash that quietly fails to compute in production therefore freezes
   the whole library against regeneration, and looks like correct behaviour
   while doing it.

   `crypto.subtle` is also async, which would push a Promise into the middle of
   block-stamping for no benefit.

   This is an implementation of a fixed public standard (FIPS 180-4), not an
   invented algorithm -- the distinction that keeps it inside backlog Rule 1.
   sha256.test.ts checks it against the published NIST vectors plus the
   multi-block and length-boundary cases, because "a hash function that is
   subtly wrong" is otherwise indistinguishable from a correct one at a glance
   and would corrupt every merge key it ever produced. */

// FIPS 180-4 §4.2.2: the first 32 bits of the fractional parts of the cube
// roots of the first 64 primes.
const K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
  0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
  0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
  0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
  0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
  0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
  0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
  0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
  0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

// FIPS 180-4 §5.3.3: fractional parts of the square roots of the first 8 primes.
const H0 = new Uint32Array([
  0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c,
  0x1f83d9ab, 0x5be0cd19,
]);

const rotr = (x: number, n: number): number => (x >>> n) | (x << (32 - n));

/** Lowercase hex SHA-256 of `input`, encoded UTF-8.
 *
 *  TextEncoder rather than a hand-rolled UTF-8 loop: it is available in every
 *  browser and in Node with no secure-context requirement, and it handles
 *  surrogate pairs and lone surrogates the same way everywhere -- note text
 *  routinely contains emoji and non-Latin scripts, and an encoder that
 *  disagreed across environments would make the same block hash differently in
 *  the browser and in the test suite. */
export function sha256Hex(input: string): string {
  const bytes = new TextEncoder().encode(input);

  // §5.1.1 padding: 0x80, then zeros, so the length is 56 mod 64, then the
  // message length in BITS as a 64-bit big-endian integer.
  const bitLen = bytes.length * 8;
  const withPad = new Uint8Array((((bytes.length + 8) >> 6) + 1) << 6);
  withPad.set(bytes);
  withPad[bytes.length] = 0x80;

  const view = new DataView(withPad.buffer);
  // The high word: a string long enough to overflow 32 bits of BIT length
  // (512 MB) cannot occur here, but writing it keeps the padding conformant
  // rather than merely adequate for our inputs.
  view.setUint32(withPad.length - 8, Math.floor(bitLen / 0x100000000));
  view.setUint32(withPad.length - 4, bitLen >>> 0);

  const h = new Uint32Array(H0);
  const w = new Uint32Array(64);

  for (let offset = 0; offset < withPad.length; offset += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getUint32(offset + i * 4);
    for (let i = 16; i < 64; i++) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }

    let [a, b, c, d, e, f, g, hh] = h;

    for (let i = 0; i < 64; i++) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const t1 = (hh + S1 + ch + K[i] + w[i]) >>> 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const t2 = (S0 + maj) >>> 0;

      hh = g;
      g = f;
      f = e;
      e = (d + t1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (t1 + t2) >>> 0;
    }

    h[0] = (h[0] + a) >>> 0;
    h[1] = (h[1] + b) >>> 0;
    h[2] = (h[2] + c) >>> 0;
    h[3] = (h[3] + d) >>> 0;
    h[4] = (h[4] + e) >>> 0;
    h[5] = (h[5] + f) >>> 0;
    h[6] = (h[6] + g) >>> 0;
    h[7] = (h[7] + hh) >>> 0;
  }

  let out = "";
  for (let i = 0; i < 8; i++) out += h[i].toString(16).padStart(8, "0");
  return out;
}
