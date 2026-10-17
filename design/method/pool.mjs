// Worker pool for evaluation tasks (design/method/worker.mjs). Tasks are
// small (a few rays of one design), so one design spreads over every worker
// and a sequential search still keeps the pool busy; there are no rounds.
// Each task belongs to a group; cancel(group) drops its queued tasks (they
// resolve to null) — a design is known invalid as soon as one ray finds a
// plate-caused stop. A worker that dies (error or exit) fails every task in
// flight or queued, and every later one: results would be incomplete.
import { cpus } from 'node:os';
import { Worker } from 'node:worker_threads';

const WORKER = new URL('./worker.mjs', import.meta.url);

// worker: the module each thread runs (it posts {ready} once loaded, then
// answers each task {id, …} with {id, ms, …} or {id, error}).
export async function makePool(n = Math.max(1, cpus().length - 1), worker = WORKER) {
  const queue = [], idle = [], all = [], pending = new Map(), cancelled = new Set();
  let next = 1, busyMs = 0, dead = null, closing = false;

  function pump() {
    while (idle.length && queue.length) {
      const job = queue.shift();
      if (cancelled.has(job.group)) { job.resolve(null); continue; }
      const w = idle.pop();
      pending.set(job.task.id, { ...job, w });
      w.postMessage(job.task);
    }
  }

  function die(e) {
    if (dead || closing) return;
    dead = e;
    for (const job of [...pending.values(), ...queue.splice(0)]) job.reject(e);
    pending.clear();
  }

  await Promise.all(Array.from({ length: n }, () => new Promise((ready, fail) => {
    const w = new Worker(worker);
    all.push(w);
    w.on('message', (m) => {
      if (m.ready) { idle.push(w); ready(); pump(); return; }
      const job = pending.get(m.id);
      if (!job) return; // the pool died meanwhile: its tasks are already failed
      pending.delete(m.id);
      busyMs += m.ms;
      idle.push(w);
      if (m.error) job.reject(new Error(`task ${JSON.stringify(job.task.objective ?? ('home' in job.task ? { home: job.task.home } : [job.task.kind, job.task.design]))}: ${m.error}`));
      else job.resolve(m);
      pump();
    });
    w.on('error', (e) => { fail(e); die(e); });
    w.on('exit', (code) => { const e = new Error(`pool worker exited (code ${code})`); fail(e); die(e); });
  })));

  return {
    size: n,
    busyMs: () => busyMs,
    run(task, { group = null } = {}) {
      if (dead) return Promise.reject(dead);
      if (group !== null && cancelled.has(group)) return Promise.resolve(null);
      return new Promise((resolve, reject) => {
        queue.push({ task: { ...task, id: next++ }, group, resolve, reject });
        pump();
      });
    },
    // Drop the group's queued tasks; tasks already running finish normally.
    cancel(group) {
      cancelled.add(group);
      for (let i = queue.length - 1; i >= 0; i--) if (queue[i].group === group) queue.splice(i, 1)[0].resolve(null);
    },
    close: () => { closing = true; return Promise.all(all.map((w) => w.terminate())); },
  };
}
