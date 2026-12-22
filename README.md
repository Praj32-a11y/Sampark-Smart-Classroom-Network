# Sampark

Sampark is a beginner-friendly, full-stack **Smart Classroom Network Performance Monitoring System**. It runs controlled local TCP/UDP communication experiments and stores measured observations in SQLite.

## Features

- Polished landing page, dashboard, architecture, communication and experiment sections
- Flask JSON APIs and SQLite persistence
- Local TCP and UDP socket service on localhost
- Concurrent client experiments with a background worker thread
- Actual response time, application-payload throughput, delivery ratio and service success calculations
- Concurrency threshold test for maximum supported users
- Experiment history, charts and clear no-test states
- Controlled per-packet delay, deterministic UDP packet drop and shared application-level rate limit

## Technology

- HTML5, CSS3 and vanilla JavaScript
- Chart.js loaded from the official CDN
- Python 3, Flask and Python standard-library networking
- SQLite through Python's built-in `sqlite3`

## Folder structure

```text
Sampark/
├── app.py                 # Flask routes and background experiment thread
├── socket_server.py       # localhost TCP/UDP socket service
├── metrics.py             # experiment runner and metric calculations
├── database.py            # SQLite schema and queries
├── requirements.txt
├── README.md
├── data/
│   └── sampark.db         # created automatically
├── templates/
│   └── index.html
└── static/
    ├── css/style.css
    └── js/app.js
```

## Windows PowerShell setup

Python 3.10 or newer is recommended.

For a first-time setup:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

If `.venv` already exists, do not run `py -m venv .venv` while it is active. On Windows, recreating an active environment can fail to replace the running `python.exe` launcher. First stop the app with `Ctrl+C`, deactivate the environment, and recreate it:

```powershell
deactivate
Remove-Item -Recurse -Force .\.venv
py -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

The `deactivate` command may report that there is no active environment if it was already inactive. That is safe to ignore.

Open `http://127.0.0.1:5000` in a browser.

The Flask application starts the local TCP/UDP socket service automatically, so one terminal is normally enough. The socket service listens only on localhost:

- TCP: `127.0.0.1:5001`
- UDP: `127.0.0.1:5002`

To run the socket service in a separate terminal instead, use:

```powershell
python socket_server.py
```

The Flask app also starts the service when it is launched, so do not run both socket-service modes at the same time. The ports can be changed with `SAMPARK_TCP_PORT` and `SAMPARK_UDP_PORT` environment variables; the app and socket service must use the same values.

## Running an experiment

1. Open the Experiments section.
2. Choose Normal, Medium, High or Limited traffic, or enter custom experiment values.
3. Optionally set controlled packet drop, delay and application rate limit.
4. Set the maximum average response threshold and minimum service success threshold.
5. Click **Run Experiment**.

The app runs a repeatable concurrency sequence (1, 2, 4, 8, 16, 32 and 50 where applicable) up to the configured limit. The progress API is polled by the browser. The experiment runs in a background thread, so the page remains responsive.

## Metric formulas

### Average response time

```text
Sum of successful request response times / successful responses
```

The result is the mean of successful requests. If there are no successful responses, the value is `N/A`.

### Throughput per user

```text
Aggregate throughput (Mbps) =
  successful received payload bytes × 8 /
  experiment duration seconds / 1,000,000

Throughput per user =
  aggregate throughput / simulated users
```

This is application-payload throughput, not physical link capacity.

### Packet delivery ratio

For UDP, valid sequenced datagrams received are divided by datagrams sent. For TCP, valid application acknowledgements received are divided by application messages sent. TCP retransmissions are handled by TCP and are not counted as lost application packets.

### Maximum simultaneous users

The highest tested concurrency level that meets both configured thresholds:

- Average response time is at or below the configured maximum
- Service success is at or above the configured minimum

If no level passes, Sampark displays **Not established**.

### Service response success rate

```text
Valid application responses / total application requests × 100
```

A timeout or invalid response is unsuccessful.

## Communication and simulation notes

- Browser-to-Flask communication uses HTTP over TCP.
- TCP uses newline-framed JSON messages.
- UDP uses JSON datagrams with sequence numbers.
- Controlled packet drop is deterministic and intentionally simulated by the local UDP server.
- Controlled delay and rate limit are application-level conditions.
- Sampark does not claim to measure physical classroom bandwidth or real deployed network behavior.

## Limitations

This project is a local educational simulation and test tool. It cannot replace measurements from a deployed classroom network. Timing results depend on the current laptop, operating system and local loopback interface.
