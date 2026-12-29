// Pure: words for the queue panel's rows, and cancelling a download there. No DOM.

// where a download comes from, in the search results' colours; null when that isn't known (found in the staging folder)
export function sourcePill(it) {
  if (!it.src && !it.source) return null;
  return {cls: "badge src-" + (it.src || it.source.toLowerCase()), text: it.source || it.src};
}

// a download waiting its turn in someone's Soulseek queue: where it is, as they last said
export function placeWords(it) {
  if (!it.place || it.state !== "queued" || it.filed || it.held) return "";
  const [n, user] = it.place;
  return (n > 1 ? "number " + n.toLocaleString("en") : "next") + " in " + user + "'s queue";
}

// still on its way: once it has finished, filing has it (and a held one waits for Retry filing)
export const canCancel = (it) => !it.filed && !it.held && (it.state === "queued" || it.state === "downloading");

export const cancelLabel = (it) => it.pack ? "Cancel pack" : "Cancel";

// what to ask first: only a pack bringing several comics asks, since they all go together
export function cancelAsk(it, items) {
  const n = it.pack ? items.filter((x) => x.pack === it.pack).length : 1;
  return n > 1 ? "Cancel the pack " + (it.pack_name || it.name || "") + "? All " + n + " comics it was bringing leave the queue." : "";
}

export function cancelSaid(it) {
  const what = it.pack ? "the pack " + (it.pack_name || it.name || "") : it.series + " #" + it.number + (it.variant ? " (variant cover)" : "");
  const then = it.pack ? " If its comics are still Wanted, automatic search can find them again."
    : it.variant ? "" : it.upgrade_from ? " Your copy stays as it is." : " If it's still Wanted, automatic search can find it again.";
  return "Cancelled " + what + "." + then + (it.src === "torrents" ? " The torrent itself stays in qBittorrent." : "");
}
