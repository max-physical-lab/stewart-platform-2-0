// Small dense linear algebra for 6×6 problems (arrays of rows).
export const zeros = (n, m = n) => Array.from({ length: n }, () => new Array(m).fill(0));

// Solve A x = b (Gaussian elimination, partial pivoting); A, b untouched.
export function solve(A, b) {
  const n = A.length, M = A.map((r, i) => [...r, b[i]]);
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
    if (Math.abs(M[p][c]) < 1e-300) throw new Error('singular matrix');
    [M[c], M[p]] = [M[p], M[c]];
    for (let r = c + 1; r < n; r++) {
      const f = M[r][c] / M[c][c];
      for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k];
    }
  }
  const x = new Array(n).fill(0);
  for (let r = n - 1; r >= 0; r--) {
    let s = M[r][n];
    for (let k = r + 1; k < n; k++) s -= M[r][k] * x[k];
    x[r] = s / M[r][r];
  }
  return x;
}

// Inverse by solving against the identity columns.
export function inverse(A) {
  const n = A.length, cols = A.map((_, j) => solve(A, A.map((__, i) => (i === j ? 1 : 0))));
  return zeros(n).map((r, i) => r.map((_, j) => cols[j][i]));
}

export const matVec = (A, x) => A.map((r) => r.reduce((s, a, k) => s + a * x[k], 0));
export const matMul = (A, B) => A.map((r) => B[0].map((_, j) => r.reduce((s, a, k) => s + a * B[k][j], 0)));
export const transpose = (A) => A[0].map((_, j) => A.map((r) => r[j]));
