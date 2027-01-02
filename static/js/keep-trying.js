// Pure: ask again until the app answers, so a page opened while it restarts fills itself. No DOM.

// get()'s answer, or null once gone() or on a plain no (a 4xx, which asking again won't change). said(text): what's wrong.
export async function keepTrying(get, {said, gone = () => false, wait = () => new Promise((r) => setTimeout(r, 3000))}) {
  while (!gone()) {
    try {
      const r = await get();
      return gone() ? null : r;
    } catch (e) {
      if (gone()) return null;
      const no = e.status >= 400 && e.status < 500;
      said(no ? e.message : e.message + ". Trying again…");
      if (no) return null;
    }
    await wait();
  }
  return null;
}
