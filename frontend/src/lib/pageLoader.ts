/** Loading page code in pieces: the page that is opened first, the others in the background, and a reload when a
 *  piece is gone because NETsync was updated while this window stayed open. */
type Loader<T> = () => Promise<T>;
const waiting: Loader<unknown>[] = [];

export function preloadable<T>(load: Loader<T>): Loader<T> {
  waiting.push(load);
  return load;
}

let background = false; // a page nobody asked for yet is loading

/** After the first page is up: fetch the other pages one at a time, so opening them is instant. */
export function preloadPages() {
  const saveData = (navigator as { connection?: { saveData?: boolean } }).connection?.saveData;
  if (saveData || import.meta.env.DEV) return;
  const next = () => {
    const load = waiting.shift();
    if (!load) return;
    background = true;
    load().then(() => { background = false; setTimeout(next, 50); }, () => { background = false; }); // opening the page tries again
  };
  setTimeout(next, 3000);
}

const RELOADED = "netsync_chunk_reload";

/** An update replaces the files, so a window from before it can no longer load a page it has not opened yet. */
export function reloadWhenOutdated() {
  window.addEventListener("vite:preloadError", (e) => {
    if (background) return; // never reload under someone's hands for a page they did not open
    const last = Number(sessionStorage.getItem(RELOADED) || 0);
    if (Date.now() - last < 60_000) return; // reloaded just now and still missing: show the error, don't loop
    sessionStorage.setItem(RELOADED, String(Date.now()));
    e.preventDefault();
    location.reload();
  });
}
