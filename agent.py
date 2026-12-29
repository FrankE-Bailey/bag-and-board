"""The one name Bag & Board gives itself to every web service it asks. Plainly its own: never a browser's, so a service
can see who is asking. Python's default is refused by some (Cloudflare, in front of most Usenet indexers)."""
import urllib.request

NAME = "BagAndBoard/1.0"


def request(url, data=None, headers=None, method=None) -> urllib.request.Request:
    """A request that says who is asking."""
    return urllib.request.Request(url, data=data, headers={**(headers or {}), "User-Agent": NAME}, method=method)
