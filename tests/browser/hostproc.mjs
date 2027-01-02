// The SIM host a browser check drives (smoke.mjs, themecheck.mjs): the emulator with its motor supply on, on a port nothing else serves, and
// gone with the check however the check ends (one that threw left its host on the port, and the next run judged that stale one).
import { spawn } from 'node:child_process';

export async function startHost(root, port) {
  const base = `http://127.0.0.1:${port}`;
  if (await fetch(base).then(() => true, () => false)) throw new Error(`port ${port} is already served: that is not this check's host (lsof -nP -iTCP:${port})`);
  const child = spawn('uv', ['run', 'python', '-m', 'host.server', String(port), '127.0.0.1', '--machine', 'emu', '--powered'], { cwd: root, stdio: ['ignore', 'ignore', 'pipe'] });
  let err = '';
  let died = false;
  child.stderr.on('data', (d) => { err += d; });
  child.on('exit', () => { died = true; });
  const kill = () => child.kill('SIGTERM');
  process.on('exit', kill);
  for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(signal, () => process.exit(1)); // (a signal skips 'exit' handlers)
  const up = async () => {
    for (let i = 0; i < 240 && !died; i += 1) {
      try { if ((await fetch(`${base}/control.html?embed=1`)).ok) return true; } catch { /* not yet */ }
      await new Promise((r) => setTimeout(r, 1000));
    }
    return false;
  };
  return { up, kill, tail: (n) => err.split('\n').filter(Boolean).slice(-n) };
}
