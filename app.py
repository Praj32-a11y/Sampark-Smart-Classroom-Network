import os
import threading
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, render_template, request

import database
import metrics
import socket_server


app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False
database.init_db()

_experiment_events = {}
_experiment_events_lock = threading.Lock()
_socket_error = None


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _json_object():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    return data


def _start_socket_service():
    global _socket_error
    try:
        socket_server.start_background_services()
        _socket_error = None
    except RuntimeError as error:
        _socket_error = str(error)


def _run_experiment(experiment_id, config, cancel_event):
    try:
        metrics.run_experiment(
            experiment_id,
            config,
            cancel_event=cancel_event,
            progress_callback=lambda progress, message: database.update_experiment(
                experiment_id, "running", progress
            ),
        )
    finally:
        with _experiment_events_lock:
            _experiment_events.pop(experiment_id, None)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def health():
    status = socket_server.get_status()
    return jsonify(
        {
            "status": "ok",
            "time": _utc_now(),
            "database": "ready",
            "socket_service": status,
            "socket_error": _socket_error,
        }
    )


@app.route("/api/message", methods=["POST"])
def classroom_message():
    started = time.perf_counter()
    data = _json_object()
    if data is None:
        return jsonify({"error": "Request body must be a JSON object"}), 400
    display_name = data.get("display_name")
    message = data.get("message")
    if not isinstance(display_name, str) or not display_name.strip():
        return jsonify({"error": "Display name is required"}), 400
    if len(display_name.strip()) > 50:
        return jsonify({"error": "Display name must be 50 characters or fewer"}), 400
    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Message is required"}), 400
    if len(message.strip()) > 500:
        return jsonify({"error": "Message must be 500 characters or fewer"}), 400

    request_id = str(uuid.uuid4())
    created_at = _utc_now()
    response = (
        f"Sampark server received '{message.strip()}' from "
        f"{display_name.strip()}."
    )
    database.save_message(
        created_at,
        display_name.strip(),
        message.strip(),
        request_id,
        response,
    )
    return jsonify(
        {
            "status": "success",
            "request_id": request_id,
            "timestamp": created_at,
            "display_name": display_name.strip(),
            "message": message.strip(),
            "response": response,
            "server_processing_ms": round(
                (time.perf_counter() - started) * 1000, 3
            ),
        }
    )


@app.route("/api/socket-test", methods=["POST"])
def socket_test():
    data = _json_object()
    if data is None:
        return jsonify({"error": "Request body must be a JSON object"}), 400
    protocol = data.get("protocol")
    message = data.get("message")
    if protocol not in {"TCP", "UDP"}:
        return jsonify({"error": "Protocol must be TCP or UDP"}), 400
    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Message is required"}), 400
    if len(message) > 1500:
        return jsonify({"error": "Message must be 1500 characters or fewer"}), 400
    try:
        if protocol == "TCP":
            elapsed, payload_bytes = socket_server.send_tcp_request(
                message, sequence=1
            )
        else:
            elapsed, payload_bytes = socket_server.send_udp_request(
                message, sequence=1
            )
        return jsonify(
            {
                "status": "success",
                "protocol": protocol,
                "sent_message": message,
                "response": message,
                "elapsed_ms": round(elapsed * 1000, 3),
                "payload_bytes": payload_bytes,
                "timestamp": _utc_now(),
            }
        )
    except (OSError, ValueError, TimeoutError, ConnectionError) as error:
        return jsonify(
            {
                "error": (
                    f"{protocol} socket communication failed: "
                    f"{type(error).__name__}"
                )
            }
        ), 503


@app.route("/api/experiments", methods=["POST"])
def start_experiment():
    data = _json_object()
    if data is None:
        return jsonify({"error": "Request body must be a JSON object"}), 400
    try:
        config = metrics.validate_config(data)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    with _experiment_events_lock:
        if any(event.is_set() is False for event in _experiment_events.values()):
            return jsonify(
                {"error": "An experiment is already running"}
            ), 409

    experiment_id = database.create_experiment(config, _utc_now())
    cancel_event = threading.Event()
    with _experiment_events_lock:
        _experiment_events[experiment_id] = cancel_event
    thread = threading.Thread(
        target=_run_experiment,
        args=(experiment_id, config, cancel_event),
        daemon=True,
    )
    thread.start()
    return jsonify(
        {
            "experiment_id": experiment_id,
            "status": "queued",
            "message": "Experiment started",
        }
    ), 202


@app.route("/api/experiments/<int:experiment_id>")
def experiment_status(experiment_id):
    experiment = database.get_experiment(experiment_id)
    if experiment is None:
        return jsonify({"error": "Experiment not found"}), 404
    return jsonify(experiment)


@app.route("/api/experiments")
def experiment_history():
    return jsonify({"experiments": database.list_experiments()})


@app.route("/api/experiments/<int:experiment_id>/stop", methods=["POST"])
def stop_experiment(experiment_id):
    with _experiment_events_lock:
        cancel_event = _experiment_events.get(experiment_id)
    if cancel_event is None:
        return jsonify({"error": "Experiment is not running"}), 409
    cancel_event.set()
    database.update_experiment(experiment_id, "stopped", 100)
    return jsonify({"status": "stopped", "experiment_id": experiment_id})


@app.route("/api/metrics/summary")
def metrics_summary():
    return jsonify(database.get_dashboard_summary())


@app.errorhandler(404)
def not_found(_error):
    return jsonify({"error": "Endpoint not found"}), 404


@app.errorhandler(500)
def server_error(_error):
    return jsonify({"error": "An unexpected server error occurred"}), 500


if __name__ == "__main__":
    database.init_db()
    _start_socket_service()
    app.run(
        host="127.0.0.1",
        port=int(os.getenv("SAMPARK_HTTP_PORT", "5000")),
        debug=False,
        use_reloader=False,
    )
