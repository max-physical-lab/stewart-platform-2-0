// The one way the pages read a host JSON answer: a refusal throws the host's own words (`{message}`, or `{error}`
// where the host sends only that; playframe sends both, and the sentence wins over the machine code), never a bare
// status another page would phrase differently; a status with no words
// (or no JSON body) throws `HTTP <status>` plus `hint`. An ok answer that is not JSON is an error (a JSON null is
// null): no caller may read an unparseable answer as an empty measurement. The exception is an answer whose status is
// itself the report (the camera's health: 503 down/dead): getJsonAny returns the body whatever the status.

/** a fetch Response -> its parsed body, or the host's refusal as an Error */
export async function unwrap(res, hint = '') {
  let body = null, parsed = true;
  try {
    body = await res.json();
  } catch {
    parsed = false;
  }
  if (!res.ok)
    throw new Error(body?.message ?? body?.error ?? `HTTP ${res.status}${hint}`);
  if (!parsed)
    throw new Error(`HTTP ${res.status}: the answer is not JSON`);
  return body;
}

/** GET `url` as JSON (the host's refusal throws, see unwrap) */
export const getJson = async (url, init) => unwrap(await fetch(url, init));

/** GET `url` as JSON whatever the status (null when the body is not JSON): for answers whose status is the report
 * itself (the camera's health: 503 down/dead), where throwing would discard the diagnosis the body carries */
export const getJsonAny = async (url, init) => {
  const r = await fetch(url, init);
  return r.json().catch(() => null);
};
