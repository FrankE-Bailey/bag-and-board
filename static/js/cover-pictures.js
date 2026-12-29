// Pure: Metron's pictures of an issue's covers, titled for the page: the ones known by name first. haveAny: the library
// has some variant of the issue, so one that can't be told by name may be it. same: {n: {name, how}} of the ones that look
// like a cover in the library: "same" is that cover, so it's left out; "art" is its art in another version.
export function missingPictures(list, haveAny, same = {}) {
  list = list.filter((p) => !(same[p.n] && same[p.n].how === "same"));
  const named = list.filter((p) => p.called), rest = list.filter((p) => !p.called);
  const art = (p) => same[p.n] ? "The same art as your " + same[p.n].name + ", in another version" : null;
  return [...named.map((p) => ({n: p.n, title: p.called, sub: art(p) || "Not in your library"})),
    ...rest.map((p) => p.guess ? {n: p.n, title: "Probably " + p.guess, sub: art(p) || (p.have ? "Looks like one you have by name" : "Not in your library")}
      : {n: p.n, title: p.name || "Variant cover", sub: art(p) || (haveAny ? "May be one you have" : "Not in your library")})];
}
