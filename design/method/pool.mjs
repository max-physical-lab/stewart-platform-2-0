// Worker pool for evaluation tasks (design/method/worker.mjs). Tasks are
// small (a few rays of one design), so one design spreads over every worker
// and a sequential search still keeps the pool busy; there are no rounds.
// Each task belongs to a group; cancel(group) drops its queued tasks (they
// resolve to null) — a design is known invalid as soon as one ray finds a
// plate-caused stop. Queues: 'now' before 'later' (speculative probes).
import { cpus } from 'node:os';
import { Worker } from 'node:worker_threads';

const WORKER = new URL('./worker.mjs', import.meta.url);

export async function makePool(n = Math.max(1, cpus().length - 1)) {
  const queues = { now: [], later: [] }, idle = [], all = [], pending = new Map();
  const cancelled = new Set();
  let next = 1, busyMs = 0, dead = null;

  function pump() {
    while (idle.length) {
      const job = queues.now.shift() ?? queues.later.shift();
      if (!job) return;
      if (cancelled.has(job.group)) { job.resolve(null); continue; }
      const w = idle.pop();
      pending.set(job.task.id, { ...job, w });
      w.postMessage(job.task);
    }
  }

  await Promise.all(Array.from({ length: n }, () => new Promise((ready, fail) => {
    const w = new Worker(WORKER);
    all.push(w);
    w.on('message', (m) => {
      if (m.ready) { idle.push(w); ready(); pump(); return; }
      const job = pending.get(m.id);
      pending.delete(m.id);
      busyMs += m.ms;
      idle.push(w);
      if (m.error) job.reject(new Error(`task ${job.task.kind} ${JSON.stringify(job.task.design)}: ${m.error}`));
      else job.resolve(m);
      pump();
    });
    w.on('error', (e) => { // a dead worker fails what it held and every later task
      dead = e;
      fail(e);
      for (const [id, job] of pending) if (job.w === w) { pending.delete(id); job.reject(e); }
    });
  })));

  return {
    size: n,
    busyMs: () => busyMs,
    run(task, { group = null, queue = 'now' } = {}) {
      if (dead) return Promise.reject(dead);
      if (group !== null && cancelled.has(group)) return Promise.resolve(null);
      return new Promise((resolve, reject) => {
        queues[queue].push({ task: { ...task, id: next++ }, group, resolve, reject });
        pump();
      });
    },
    // Drop the group's queued tasks; tasks already running finish normally.
    cancel(group) {
      cancelled.add(group);
      for (const q of Object.values(queues)) {
        for (let i = q.length - 1; i >= 0; i--) if (q[i].group === group) q.splice(i, 1)[0].resolve(null);
      }
    },
    // A group that may be run again later (a cancelled speculative probe).
    reopen: (group) => cancelled.delete(group),
    // Move a group's queued tasks from 'later' to 'now' (a probe became needed).
    promote(group) {
      const moved = queues.later.filter((j) => j.group === group);
      queues.later = queues.later.filter((j) => j.group !== group);
      queues.now.push(...moved);
    },
    close: () => Promise.all(all.map((w) => w.terminate())),
  };
}
