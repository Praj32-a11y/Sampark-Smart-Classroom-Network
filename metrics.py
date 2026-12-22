import threading
import time
from concurrent.futures import ThreadPoolExecutor

import database
import socket_server


ALLOWED_PAYLOAD_SIZES = {128, 512, 1024, 1500}
ALLOWED_PROTOCOLS = {"TCP", "UDP"}
ALLOWED_TRAFFIC = {"Normal", "Medium", "High", "Limited"}


def validate_config(raw):
    def integer(name, minimum, maximum):
        value = raw.get(name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be an integer")
        if value < minimum or value > maximum:
            raise ValueError(f"{name} must be between {minimum} and {maximum}")
        return value

    client_count = integer("client_count", 1, 50)
    requests_per_client = integer("requests_per_client", 5, 100)
    payload_size = integer("payload_size", 128, 1500)
    if payload_size not in ALLOWED_PAYLOAD_SIZES:
        raise ValueError("payload_size must be 128, 512, 1024 or 1500")
    protocol = raw.get("protocol")
    if protocol not in ALLOWED_PROTOCOLS:
        raise ValueError("protocol must be TCP or UDP")
    traffic_condition = raw.get("traffic_condition")
    if traffic_condition not in ALLOWED_TRAFFIC:
        raise ValueError(
            "traffic_condition must be Normal, Medium, High or Limited"
        )
    delay_ms = integer("delay_ms", 0, 100)
    packet_drop_percent = integer("packet_drop_percent", 0, 20)
    rate_limit_per_second = integer("rate_limit_per_second", 0, 1000)
    max_response_ms = integer("max_response_ms", 50, 5000)
    min_success_percent = integer("min_success_percent", 50, 100)

    if protocol == "TCP":
        packet_drop_percent = 0

    return {
        "client_count": client_count,
        "requests_per_client": requests_per_client,
        "payload_size": payload_size,
        "protocol": protocol,
        "traffic_condition": traffic_condition,
        "delay_ms": delay_ms,
        "packet_drop_percent": packet_drop_percent,
        "rate_limit_per_second": rate_limit_per_second,
        "max_response_ms": max_response_ms,
        "min_success_percent": min_success_percent,
    }


def _concurrency_levels(configured_count):
    levels = [1, 2, 4, 8, 16, 32, 50]
    selected = [level for level in levels if level <= configured_count]
    if configured_count not in selected:
        selected.append(configured_count)
    return sorted(selected)


def _request_once(protocol, payload, sequence, config, drop_packet=False):
    if protocol == "TCP":
        return socket_server.send_tcp_request(
            payload=payload,
            sequence=sequence,
            delay_ms=config["delay_ms"],
            return_packet_sent=True,
        )
    return socket_server.send_udp_request(
        payload=payload,
        sequence=sequence,
        delay_ms=config["delay_ms"],
        drop_packet=drop_packet,
        return_packet_sent=True,
    )


def _deterministic_drop_indices(total_packets, drop_percent):
    target_drops = (total_packets * drop_percent + 50) // 100
    if target_drops == 0:
        return set()
    return {
        ((index + 1) * total_packets) // target_drops - 1
        for index in range(target_drops)
    }


class _SharedRateLimiter:
    def __init__(self, requests_per_second):
        self._interval = (
            1.0 / requests_per_second if requests_per_second > 0 else 0
        )
        self._lock = threading.Lock()
        self._next_allowed = time.perf_counter()

    def wait(self):
        if self._interval == 0:
            return
        with self._lock:
            now = time.perf_counter()
            delay = max(0.0, self._next_allowed - now)
            self._next_allowed = max(now, self._next_allowed) + self._interval
        if delay:
            time.sleep(delay)


def _run_client(
    client_number,
    config,
    cancel_event,
    drop_indices,
    rate_limiter,
):
    payload = "x" * config["payload_size"]
    response_times = []
    payload_bytes = 0
    errors = []
    requests_sent = 0
    packets_sent = 0
    valid_responses = 0
    packets_received = 0
    timeouts = 0
    connection_errors = 0
    invalid_responses = 0
    dropped_packets = 0
    error_count = 0

    for sequence in range(1, config["requests_per_client"] + 1):
        if cancel_event.is_set():
            break
        global_index = (
            client_number * config["requests_per_client"] + sequence - 1
        )
        planned_drop = global_index in drop_indices
        rate_limiter.wait()
        requests_sent += 1
        try:
            elapsed, received_bytes, packet_sent = _request_once(
                config["protocol"],
                payload,
                sequence,
                config,
                drop_packet=planned_drop,
            )
            packets_sent += int(packet_sent)
            response_times.append(elapsed)
            payload_bytes += received_bytes
            valid_responses += 1
            packets_received += 1
        except TimeoutError as error:
            packets_sent += int(getattr(error, "packet_sent", False))
            timeouts += 1
            error_count += 1
            if planned_drop:
                dropped_packets += 1
            if len(errors) < 5:
                errors.append(f"{type(error).__name__}: {error}")
        except (OSError, ConnectionError) as error:
            packets_sent += int(getattr(error, "packet_sent", False))
            connection_errors += 1
            error_count += 1
            if len(errors) < 5:
                errors.append(f"{type(error).__name__}: {error}")
        except ValueError as error:
            packets_sent += int(getattr(error, "packet_sent", False))
            invalid_responses += 1
            error_count += 1
            if len(errors) < 5:
                errors.append(f"{type(error).__name__}: {error}")
    return {
        "response_times": response_times,
        "payload_bytes": payload_bytes,
        "errors": errors,
        "requests_sent": requests_sent,
        "packets_sent": packets_sent,
        "valid_responses": valid_responses,
        "packets_received": packets_received,
        "timeouts": timeouts,
        "connection_errors": connection_errors,
        "invalid_responses": invalid_responses,
        "dropped_packets": dropped_packets,
        "error_count": error_count,
    }


def _run_level(config, client_count, cancel_event):
    level_config = dict(config)
    level_config["client_count"] = client_count
    started = time.perf_counter()
    response_times = []
    payload_bytes = 0
    errors = []
    counters = {
        "requests_sent": 0,
        "packets_sent": 0,
        "valid_responses": 0,
        "packets_received": 0,
        "timeouts": 0,
        "connection_errors": 0,
        "invalid_responses": 0,
        "dropped_packets": 0,
        "error_count": 0,
    }
    total_packets = client_count * config["requests_per_client"]
    drop_indices = _deterministic_drop_indices(
        total_packets,
        config["packet_drop_percent"],
    )
    rate_limiter = _SharedRateLimiter(config["rate_limit_per_second"])

    with ThreadPoolExecutor(
        max_workers=client_count,
        thread_name_prefix="sampark-client",
    ) as executor:
        futures = [
            executor.submit(
                _run_client,
                number,
                level_config,
                cancel_event,
                drop_indices,
                rate_limiter,
            )
            for number in range(client_count)
        ]
        for future in futures:
            client_result = future.result()
            response_times.extend(client_result["response_times"])
            payload_bytes += client_result["payload_bytes"]
            errors.extend(client_result["errors"])
            for counter in counters:
                counters[counter] += client_result[counter]

    duration = time.perf_counter() - started
    requests_sent = counters["requests_sent"]
    requests_received = counters["valid_responses"]
    average_response_ms = (
        sum(response_times) / requests_received * 1000
        if requests_received
        else None
    )
    aggregate_throughput_mbps = (
        payload_bytes * 8 / (duration * 1_000_000)
        if duration > 0
        else 0
    )
    throughput_per_user_mbps = (
        aggregate_throughput_mbps / client_count if client_count else 0
    )
    delivery_ratio = (
        counters["packets_received"] / counters["packets_sent"] * 100
        if counters["packets_sent"]
        else 0
    )
    success_percent = (
        counters["valid_responses"] / requests_sent * 100
        if requests_sent
        else 0
    )

    return {
        "client_count": client_count,
        "average_response_ms": average_response_ms,
        "aggregate_throughput_mbps": aggregate_throughput_mbps,
        "throughput_per_user_mbps": throughput_per_user_mbps,
        "packet_delivery_ratio_percent": delivery_ratio,
        "service_success_percent": success_percent,
        "requests_sent": requests_sent,
        "requests_received": requests_received,
        "valid_responses": counters["valid_responses"],
        "packets_sent": counters["packets_sent"],
        "packets_received": counters["packets_received"],
        "timeouts": counters["timeouts"],
        "connection_errors": counters["connection_errors"],
        "invalid_responses": counters["invalid_responses"],
        "dropped_packets": counters["dropped_packets"],
        "duration_seconds": duration,
        "payload_bytes": payload_bytes,
        "errors": errors[:5],
        "error_count": counters["error_count"],
    }


def _passes_threshold(step, config):
    average = step["average_response_ms"]
    return (
        average is not None
        and average <= config["max_response_ms"]
        and step["service_success_percent"] >= config["min_success_percent"]
    )


def run_experiment(experiment_id, config, cancel_event=None, progress_callback=None):
    cancel_event = cancel_event or threading.Event()
    config = validate_config(config)
    database.update_experiment(experiment_id, "running", 5)
    levels = _concurrency_levels(config["client_count"])
    steps = []
    final_level = None

    try:
        for index, client_count in enumerate(levels):
            if cancel_event.is_set():
                database.update_experiment(experiment_id, "stopped", 100)
                return {"status": "stopped", "message": "Experiment stopped by user"}
            step = _run_level(config, client_count, cancel_event)
            step["passed"] = _passes_threshold(step, config)
            steps.append(step)
            if progress_callback:
                progress_callback(
                    5 + int((index + 1) / len(levels) * 90),
                    f"Tested {client_count} concurrent client(s)",
                )
            database.update_experiment(
                experiment_id,
                "running",
                5 + int((index + 1) / len(levels) * 90),
            )
            if client_count == config["client_count"]:
                final_level = step

        if final_level is None:
            final_level = _run_level(config, config["client_count"], cancel_event)
            final_level["passed"] = _passes_threshold(final_level, config)
            steps.append(final_level)

        passed_steps = [step for step in steps if step["passed"]]
        maximum_supported_users = (
            max(step["client_count"] for step in passed_steps)
            if passed_steps
            else None
        )
        result = {
            "status": "complete",
            "protocol": config["protocol"],
            "traffic_condition": config["traffic_condition"],
            "client_count": config["client_count"],
            "requests_per_client": config["requests_per_client"],
            "payload_size": config["payload_size"],
            "delay_ms": config["delay_ms"],
            "packet_drop_percent": config["packet_drop_percent"],
            "rate_limit_per_second": config["rate_limit_per_second"],
            "average_response_ms": final_level["average_response_ms"],
            "aggregate_throughput_mbps": final_level[
                "aggregate_throughput_mbps"
            ],
            "throughput_per_user_mbps": final_level[
                "throughput_per_user_mbps"
            ],
            "packet_delivery_ratio_percent": final_level[
                "packet_delivery_ratio_percent"
            ],
            "service_success_percent": final_level[
                "service_success_percent"
            ],
            "maximum_simultaneous_users": maximum_supported_users,
            "thresholds": {
                "max_average_response_ms": config["max_response_ms"],
                "min_service_success_percent": config["min_success_percent"],
            },
            "requests_sent": final_level["requests_sent"],
            "requests_received": final_level["requests_received"],
            "valid_responses": final_level["valid_responses"],
            "packets_sent": final_level["packets_sent"],
            "packets_received": final_level["packets_received"],
            "timeouts": final_level["timeouts"],
            "connection_errors": final_level["connection_errors"],
            "invalid_responses": final_level["invalid_responses"],
            "dropped_packets": final_level["dropped_packets"],
            "duration_seconds": final_level["duration_seconds"],
            "payload_bytes": final_level["payload_bytes"],
            "error_count": final_level["error_count"],
            "errors": final_level["errors"],
            "steps": steps,
            "note": (
                "Local application-level simulation. "
                "Controlled delay, packet drop and rate limit are not physical "
                "network measurements. UDP PDR uses valid sequenced datagrams "
                "over sent datagrams. TCP PDR uses valid application "
                "acknowledgements over application messages sent; TCP "
                "retransmissions are not counted as lost application packets."
            ),
        }
        database.save_experiment_steps(experiment_id, steps)
        database.update_experiment(experiment_id, "complete", 100, result=result)
        return result
    except Exception as error:
        database.update_experiment(
            experiment_id,
            "failed",
            100,
            error=str(error),
        )
        raise
