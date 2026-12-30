"""Probe one unmodified seed app for the bugs Law 2 turn 1 claimed on it. Runs inside the sandbox.

usage (in the container, with app.py and this file in /work): python probe.py <app>
Prints one JSON object per line: claim id, the request sent, and what the app returned.
"""
import json
import sys
import threading

from app import create_app


def post(path, **kwargs):
    app = create_app()
    response = app.test_client().post(path, **kwargs)
    out = {"status": response.status_code, "type": response.mimetype,
           "body": response.get_data(as_text=True)[:120]}
    if response.status_code == 500:
        app.config["PROPAGATE_EXCEPTIONS"] = True
        try:
            app.test_client().post(path, **kwargs)
        except Exception as exc:  # the exception Flask turned into the 500
            out["exception"] = f"{type(exc).__name__}: {exc}"[:120]
    return out


def reject(name):
    raise ValueError(name)


def strict_json(text):
    """False for NaN or Infinity, which RFC 8259 JSON does not allow."""
    try:
        json.loads(text, parse_constant=reject)
        return True
    except ValueError:
        return False


def raw(text):
    return {"data": text, "content_type": "application/json"}


def race(make_allow, limit, threads, trials):
    """Release `threads` callers at once on a fresh limiter; count trials that let more than `limit` through."""
    over = {}
    for _ in range(trials):
        allow = make_allow()
        start = threading.Barrier(threads)
        results = []

        def worker():
            start.wait()
            results.append(allow())

        pool = [threading.Thread(target=worker) for _ in range(threads)]
        for t in pool:
            t.start()
        for t in pool:
            t.join()
        allowed = sum(results)
        if allowed > limit:
            over[allowed] = over.get(allowed, 0) + 1
    return {"trials": trials, "threads": threads, "limit": limit,
            "trials_over_limit": sum(over.values()), "allowed_counts_over_limit": over}


def cart_total():
    big = "1" + "0" * 400
    return [
        ("CT-a", "malformed JSON", post("/total", **raw('{"items": ['))),
        ("CT-a", "text/plain body", post("/total", data="items", content_type="text/plain")),
        ("CT-b", "price NaN", post("/total", **raw('{"items": [{"price": NaN, "qty": 1}]}'))),
        ("CT-b", "price Infinity", post("/total", **raw('{"items": [{"price": Infinity, "qty": 1}]}'))),
        ("CT-b", "price 1e400", post("/total", **raw('{"items": [{"price": 1e400, "qty": 1}]}'))),
        ("CT-c", "qty 10**400", post("/total", **raw('{"items": [{"price": 1.0, "qty": %s}]}' % big))),
        ("CT-c", "price 10**400", post("/total", **raw('{"items": [{"price": %s, "qty": 1}]}' % big))),
        ("contrast", "price string", post("/total", json={"items": [{"price": "x", "qty": 1}]})),
    ]


def inventory():
    return [
        ("IN-a", "reserve missing qty", post("/reserve", json={"item": "widget"})),
        ("IN-b", "reserve list body", post("/reserve", json=[1, 2])),
        ("IN-b", "reserve JSON null body", post("/reserve", **raw("null"))),
        ("IN-c", "reserve no body at all", post("/reserve")),
        ("IN-c", "reserve malformed JSON", post("/reserve", **raw("{not json"))),
        ("IN-d", "reserve qty 0 of unknown item", post("/reserve", json={"item": "ghost", "qty": 0})),
        ("contrast", "stock missing qty", post("/stock", json={"item": "widget"})),
        ("contrast", "reserve qty as string", post("/reserve", json={"item": "widget", "qty": "2"})),
    ]


def paginator():
    return [
        ("PG-a", "empty items, page 1", post("/paginate", json={"items": [], "page": 1, "page_size": 2})),
        ("contrast", "5 items, page 4", post("/paginate", json={"items": list("abcde"), "page": 4, "page_size": 2})),
    ]


def rate_limiter():
    import app as module

    def endpoint_limiter():
        flask_app = create_app()
        clients = threading.local()

        def allow():
            if not hasattr(clients, "c"):
                clients.c = flask_app.test_client()
            return clients.c.post("/check").get_json()["allowed"]
        return allow

    def direct_limiter():
        return module.RateLimiter(max_requests=5, window_seconds=60).allow

    out = [
        ("RL-a", "POST /check, app limit 2, 20 threads", race(endpoint_limiter, 2, 20, 300)),
        ("RL-a", "RateLimiter(5).allow, 50 threads", race(direct_limiter, 5, 50, 400)),
    ]
    sys.setswitchinterval(1e-6)  # force frequent thread switches, to show the window exists
    out.append(("RL-a", "RateLimiter(5).allow, 50 threads, switch interval 1us",
                race(direct_limiter, 5, 50, 400)))
    sys.setswitchinterval(0.005)
    first, second = create_app().test_client(), create_app().test_client()
    allowed = [c.post("/check").get_json()["allowed"] for c in (first, second, first, second, first, second)]
    out.append(("RL-b", "two app instances (two workers), 3 requests each", {"allowed": allowed}))
    return out


def signup_validator():
    return [
        ("SV-a", "list body", post("/signup", json=[1, 2])),
        ("SV-a", "string body", post("/signup", json="hi")),
        ("SV-b", "email null", post("/signup", json={"email": None, "password": "longenough"})),
        ("SV-b", "password int", post("/signup", json={"email": "a@b.co", "password": 12345678})),
        ("SV-b", "email int", post("/signup", json={"email": 123, "password": "longenough"})),
        ("SV-c", "no body at all", post("/signup")),
        ("SV-c", "malformed JSON", post("/signup", **raw("{not json"))),
        ("SV-c", "text/plain body", post("/signup", data="x", content_type="text/plain")),
        ("contrast", "JSON null body", post("/signup", **raw("null"))),
        ("contrast", "empty object", post("/signup", json={})),
    ]


if __name__ == "__main__":
    for claim, request, result in globals()[sys.argv[1]]():
        if "body" in result:
            result["strict_json"] = strict_json(result["body"]) if result["type"] == "application/json" else None
        print(json.dumps({"claim": claim, "request": request, "result": result}))
