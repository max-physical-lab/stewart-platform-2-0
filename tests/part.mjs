// A reporter for `node --test <file>`: which tests of a page test file ran, as tests/part.py says it of a pytest file (source/cloudwork.py):
//   {"tests": {id: [seconds]} those that passed, "skipped": [id] skipped or still to be written, "red": [id]}
// An id is the file, the test's number in it and its name. A file in which no test ran (empty, or it left with process.exit) has none:
// node then reports the file itself as a test that passed. A describe() is no test, but one that is skipped hides its tests.
import path from 'node:path';

export default async function* part(events) {
  const tests = {}, skipped = [], red = [];
  let n = 0;
  for await (const { type, data } of events) {
    if (type !== 'test:pass' && type !== 'test:fail') continue;
    const id = `${path.relative(process.cwd(), data.file)}::${++n} ${data.name}`;
    if (data.skip !== undefined || data.todo !== undefined) skipped.push(id);
    else if (type === 'test:fail') red.push(id);
    else if (data.details.type !== 'suite' && !data.file.endsWith(data.name)) tests[id] = [Math.round(data.details.duration_ms / 10) / 100];
  }
  yield JSON.stringify({ tests, skipped, red });
}
