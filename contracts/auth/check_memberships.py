"""Run against a disposable test environment. Creates a student, two requests and a draft."""
import base64
import getpass
import json
import os
import secrets
import uuid
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def call(path, data, expected, token=None):
    url = urlsplit(os.getenv("GATEWAY_URL", "http://127.0.0.1:8000"))
    check(url.hostname and not url.username and not url.password and url.path in ("", "/")
          and not url.query and not url.fragment, "Expected gateway origin")
    if url.scheme == "https":
        connection = HTTPSConnection(url.hostname, url.port, timeout=15)
    else:
        check(url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"),
              "Remote gateway requires HTTPS")
        connection = HTTPConnection(url.hostname, url.port, timeout=15)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if path == "submissions":
        headers["Idempotency-Key"] = str(uuid.uuid4())
    try:
        connection.request("POST", "/api/v1/" + path, json.dumps(data).encode(), headers)
        response = connection.getresponse()
        check(response.status == expected,
              f"{path}: expected {expected}, got {response.status}, "
              f"correlation ID {response.getheader('X-Correlation-ID')}")
        return json.load(response)
    finally:
        connection.close()


def main():
    reviewer = os.getenv("REVIEWER_TOKEN") or getpass.getpass("Moderator access token: ")
    cases = []
    for suffix, number, decision in (("A", 1, "VERIFIED"), ("B", 2, "REJECTED")):
        org = os.getenv("ORG_" + suffix, str(uuid.UUID(int=number)))
        place = os.getenv("PLACE_" + suffix, f"019a0000-0000-7000-8000-00000000000{number}")
        offer = os.getenv("OFFER_" + suffix, f"019a0000-0000-7000-8000-0000000000{number}1")
        cases.append((str(uuid.UUID(org)), str(uuid.UUID(place)), str(uuid.UUID(offer)), decision))
    check(all(a != b for a, b in zip(*cases)), "Use two distinct fixtures")
    credentials = {"email": f"membership-{uuid.uuid4()}@example.com",
                   "password": secrets.token_urlsafe(24)}
    call("auth/register", dict(credentials, displayName="Membership test"), 201)
    pair = call("auth/login", credentials, 200)
    for org, _, _, decision in cases:
        request = call("me/memberships", {"organizationId": org, "evidence": "Demo letter"},
                       201, pair["accessToken"])
        result = call(f"users/membership-requests/{request['id']}/decision",
                      {"decision": decision, "reason": "Demo review"}, 200, reviewer)
        check(result["status"] == decision and result["decidedAt"] and result["decidedBy"],
              "Decision missing")
    pair = call("auth/refresh", {"refreshToken": pair["refreshToken"]}, 200)
    token = pair["accessToken"]
    claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "==="))
    check(claims.get("org_ids") == [cases[0][0]] and "ORG_REPRESENTATIVE" in claims["roles"],
          "Unexpected membership claims")
    for _, place, offer, decision in cases:
        expected = 201 if decision == "VERIFIED" else 403
        result = call("submissions", {"type": "CHANGE", "targetPlaceId": place,
                      "targetOfferId": offer, "payload": {}}, expected, token)
        if expected == 403:
            check(result.get("code") == "ORGANIZATION_FORBIDDEN", "Wrong reason for denial")
        else:
            check(result.get("status") == "DRAFT", "Unexpected status")
        print(decision, expected, result.get("status") if expected == 201 else result["code"])


if __name__ == "__main__":
    main()
