"""Check that the private copy keeps strangers out, before anyone gets the link.

Run:  python check_private.py https://YOUR-API.onrender.com https://YOUR-PAGE.onrender.com

It needs no password, saves no reports and never calls Claude. It does use up your
5 password guesses, so you can't log in from this network for the next 15 minutes.
"""
import json
import sys
import urllib.error
import urllib.request


def ask(url, body=None, headers=None):
    """Returns (status, text). Waits up to 90 seconds, in case a free server is waking up."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url, data, {"Content-Type": "application/json", "User-Agent": "check-private", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=90) as reply:
            return reply.status, reply.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def main(api, page):
    failed = []

    def check(name, ok, got):
        print(f"{'ok  ' if ok else 'FAIL'}  {name}" + ("" if ok else f"  (got {got[0]}: {got[1][:150]})"))
        if not ok:
            failed.append(name)

    for path in ("/tickets", "/tickets/confirmed", "/agent-status"):
        got = ask(api + path)
        check(f"{path} needs a login", got[0] == 401, got)

    spam = {"submit_id": "private-check", "app": "front-desk-board", "type": "bug",
            "subject": "x", "description": "x", "website": "x"}
    got = ask(api + "/inbox", spam)
    check("the spam trap refuses a report", got[0] == 400, got)

    got = ask(page + "/report?app=front-desk-board")
    check("the report page opens", got[0] == 200 and 'id="root"' in got[1], got)

    # A different made-up address each time. If one were believed, every guess would look
    # like a new visitor and the limit would never stop them.
    for n in range(1, 7):
        fake = f"203.0.113.{n}"
        got = ask(api + "/login", {"password": "wrong on purpose"}, {"X-Forwarded-For": fake})
        if got[0] == 429:
            break
    check("wrong passwords are limited, even with made-up addresses",
          got[0] == 429 and "Too many wrong passwords" in got[1], got)

    if failed:
        sys.exit(f"\n{len(failed)} failed. Don't share the link yet.")
    print("\nAll passed. Now log in from a phone on mobile data while this network is blocked.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: python check_private.py API_ADDRESS PAGE_ADDRESS")
    main(*(address.rstrip("/") for address in sys.argv[1:]))
