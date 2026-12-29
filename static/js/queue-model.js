// Pure: cancelling a download in the queue panel. No DOM.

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
