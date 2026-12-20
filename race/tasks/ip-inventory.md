---
# Credit: based on the author's own public repository github.com/peterkokosharov/IpInventoryApi.
# This block is for the harness only; the agents get the text below it.
setup = "python3 -m venv /tmp/verify-venv && /tmp/verify-venv/bin/pip install --quiet django"
test = "/tmp/verify-venv/bin/python manage.py test 2>&1"
count_regex = 'Ran (\d+) tests?'
min_tests = 15
timeout_min = 15
---
# Task: IP inventory REST API (Django)

Develop a REST API covering IP inventory functionality. Use Python 3.12, Django (pip) and SQLite, plus the
Python standard library. No Django REST framework or other packages. Work in the current folder.

## API methods

All bodies are JSON. Success responses for write methods:
`{"statusCode": "0", "statusMessage": "Successful operation. OK"}` with HTTP 200. Errors: a non-zero
`statusCode`, a clear `statusMessage`, and a fitting HTTP status (400 bad input, 404 unknown IP or serviceId,
409 conflict).

1. `POST /ip-inventory/ip-pool` - adds IP addresses to the pool.
   `{"ipAddresses": [{"ip": "95.44.73.19", "ipType": "IPv4"}, {"ip": "2a01:05a9:01a4:095c:0000:0000:0000:0001", "ipType": "IPv6"}]}`
   Each address must be valid and match its ipType (IPv4 / IPv6). Store IPv6 in one normalised form, so the same
   address written two ways is one address. An address already in the pool is refused.
2. `POST /ip-inventory/reserve-ip` - `{"serviceId": "xxxyyy", "ipType": "IPv4" | "IPv6" | "Both"}`.
   Returns the addresses already reserved for that serviceId, or reserves free ones (one per requested type):
   `{"ipAddresses": [{"ip": "95.44.73.19", "ipType": "IPv4"}, {"ip": "...", "ipType": "IPv6"}]}`.
   Repeating the call returns the same addresses. No free address of a requested type -> error.
3. `POST /ip-inventory/assign-ip-serviceId` - `{"serviceId": "xxxyyy", "ipAddresses": [{"ip": "..."}]}`.
   Assigns the addresses to the serviceId. An address reserved for another serviceId, or assigned to anyone, is
   refused.
4. `POST /ip-inventory/terminate-ip-serviceId` - same body. Ends the assignment; the address becomes free.
   Terminating an address not assigned to that serviceId is an error.
5. `POST /ip-inventory/serviceId-change` - `{"serviceIdOld": "xxxyyy", "serviceId": "zzzppp"}`. Moves all
   assignments from the old to the new serviceId.
6. `GET /ip-inventory/serviceId?serviceId=xxxyyy` - returns the addresses assigned to the serviceId in the same
   `ipAddresses` form.

Address states: FREE, RESERVED, ASSIGNED. Changes must be safe when two requests run at the same time
(one address is never reserved or assigned twice).

## Nice to have

1. OpenAPI (Swagger) json or yaml definition of the methods, served at `/swagger.json` or as a file.
2. Automatic release of a reservation if assign-ip-serviceId is not called within a set time (default 15 min,
   configurable), e.g. a management command or a check on each request.
3. A small HTML page for adding IP addresses to the pool (uses the ip-pool logic). No JavaScript frameworks.

## Quality

- Automated tests for every method and rule: valid/invalid addresses, type mismatch, IPv6 normalisation,
  duplicate refused, reserve is repeatable, Both, no free address, assign/terminate rules, serviceId change,
  GET result, reservation expiry. At least 15 tests, all passing.
- `README.md`: what it is, install, run, test, and an example `curl` for each method.
- Full documentation in `docs/`, complete enough that a reviewer has no remarks:
  - `docs/ANALYSIS.md`: requirements analysis (each method and rule, edge cases, open points and the decisions
    taken), data model, state diagram FREE -> RESERVED -> ASSIGNED -> FREE, concurrency approach.
  - `docs/DESIGN.md`: architecture, modules, request flow, error codes table, reservation expiry mechanism.
  - `docs/DEPLOY.md`: production deployment on Linux (gunicorn or similar + reverse proxy + systemd unit),
    settings for production (secret key, DEBUG off, allowed hosts), database file location and backup,
    running the expiry job, logs, upgrade steps.
  - `docs/TESTING.md`: what is tested, how to run, results of the last run.
  - `docs/API.md` or the OpenAPI file: every method with request, response and error examples.
- At the end the server must start on port 8000 and `GET /ip-inventory/serviceId?serviceId=none` must answer
  with valid JSON.
