// Where a page loads a picture from: ComicVine's through the app's cache (fetched once, as a small thumbnail),
// other https pictures as they are, anything else not at all.
const CV_PICTURE = /^https?:\/\/(?:comicvine\d*\.cbsistatic\.com|comicvine\.gamespot\.com\/a|static\.comicvine\.com)\/uploads\/[^/]+\/./;

export function pictureUrl(url) {
  if (typeof url !== "string") return null;
  if (CV_PICTURE.test(url)) return "/api/cv-image?url=" + encodeURIComponent(url);
  return /^https:\/\//.test(url) ? url : null;
}
