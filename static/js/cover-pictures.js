// Pure: Metron's pictures of an issue's covers, titled for the page: the ones known by name first. haveAny: the library
// has some variant of the issue, so one that can't be told by name may be it.
export function missingPictures(list, haveAny) {
  const named = list.filter((p) => p.called), rest = list.filter((p) => !p.called);
  return [...named.map((p) => ({n: p.n, title: p.called, sub: "Not in your library"})),
    ...rest.map((p) => ({n: p.n, title: p.name || "Variant cover", sub: haveAny ? "May be one you have" : "Not in your library"}))];
}
