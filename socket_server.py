import json
import os
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor


HOST = "127.0.0.1"
TCP_PORT = int(os.getenv("SAMPARK_TCP_PORT", "5001"))
UDP_PORT = int(os.getenv("SAMPARK_UDP_PORT", "5002"))
SOCKET_TIMEOUT = 1.5

_lock = threading.Lock()
_tcp_socket = None
_udp_socket = None
_tcp_thread = None
_udp_thread = None
_stop_event = threading.Event()


def _encode(message):
    return json.dumps(message, separators=(",", ":")).encode("utf-8")


def _decode(raw):
    return json.loads(raw.decode("utf-8"))


def _validate_request(message):
    if not isinstance(message, dict):
        raise ValueError("Request must be a JSON object")
    if message.get("request_id") is None or message.get("sequence") is None:
        raise ValueError("Request is missing request_id or sequence")
    payload = message.get("payload")
    if not isinstance(payload, str):
        raise ValueError("Payload must be a string")
    if len(payload) > 1500:
        raise ValueError("Payload exceeds 1500 bytes")
    return message


def _build_response(request, delay_ms=0, drop=False):
    if delay_ms:
        time.sleep(delay_ms / 1000.0)
    if drop:
        return None
    payload = request["payload"]
    return {
        "status": "ok",
        "request_id": request["request_id"],
        "sequence": request["sequence"],
        "payload": payload,
        "server_timestamp": time.time(),
    }


def _handle_tcp_client(client_socket, address):
    with client_socket:
        client_socket.settimeout(SOCKET_TIMEOUT)
        buffer = b""
        try:
            while not _stop_event.is_set():
                while b"\n" not in buffer:
                    chunk = client_socket.recv(4096)
                    if not chunk:
                        return
                    buffer += chunk
                    if len(buffer) > 10000:
                        raise ValueError("Request too large")
                line, buffer = buffer.split(b"\n", 1)
                request = _validate_request(_decode(line))
                response = _build_response(
                    request, delay_ms=int(request.get("delay_ms", 0))
                )
                client_socket.sendall(_encode(response) + b"\n")
        except (ValueError, json.JSONDecodeError, OSError, socket.timeout):
            try:
                error = {
                    "status": "error",
                    "error": "Invalid request or connection failure",
                }
                client_socket.sendall(_encode(error) + b"\n")
            except OSError:
                pass


def _tcp_listener():
    while not _stop_event.is_set():
        try:
            client_socket, address = _tcp_socket.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(
            target=_handle_tcp_client,
            args=(client_socket, address),
            daemon=True,
        ).start()


def _udp_handler(data, address, server_socket):
    try:
        request = _validate_request(_decode(data))
        drop_packet = request.get("drop_packet")
        if drop_packet is None:
            drop_percent = int(request.get("drop_percent", 0))
            sequence = int(request["sequence"])
            drop_packet = ((sequence * 37) % 100) < drop_percent
        response = _build_response(
            request,
            delay_ms=int(request.get("delay_ms", 0)),
            drop=bool(drop_packet),
        )
        if response is not None:
            server_socket.sendto(_encode(response), address)
    except (ValueError, json.JSONDecodeError, OSError):
        return


def _udp_listener():
    with ThreadPoolExecutor(max_workers=32, thread_name_prefix="sampark-udp") as executor:
        while not _stop_event.is_set():
            try:
                data, address = _udp_socket.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                break
            executor.submit(_udp_handler, data, address, _udp_socket)


def start_background_services():
    global _tcp_socket, _udp_socket, _tcp_thread, _udp_thread
    with _lock:
        if _tcp_thread and _tcp_thread.is_alive():
            return
        _stop_event.clear()
        tcp_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tcp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            tcp_socket.bind((HOST, TCP_PORT))
            udp_socket.bind((HOST, UDP_PORT))
        except OSError as error:
            tcp_socket.close()
            udp_socket.close()
            raise RuntimeError(
                f"Could not bind localhost socket ports {TCP_PORT}/{UDP_PORT}: {error}"
            ) from error
        tcp_socket.listen()
        tcp_socket.settimeout(0.5)
        udp_socket.settimeout(0.5)
        _tcp_socket = tcp_socket
        _udp_socket = udp_socket
        _tcp_thread = threading.Thread(target=_tcp_listener, daemon=True)
        _udp_thread = threading.Thread(target=_udp_listener, daemon=True)
        _tcp_thread.start()
        _udp_thread.start()


def stop_background_services():
    global _tcp_socket, _udp_socket
    _stop_event.set()
    if _tcp_socket:
        _tcp_socket.close()
    if _udp_socket:
        _udp_socket.close()
    _tcp_socket = None
    _udp_socket = None


def get_status():
    return {
        "tcp": bool(_tcp_thread and _tcp_thread.is_alive()),
        "udp": bool(_udp_thread and _udp_thread.is_alive()),
        "host": HOST,
        "tcp_port": TCP_PORT,
        "udp_port": UDP_PORT,
    }


def _validate_response(response, request_id, sequence):
    return (
        isinstance(response, dict)
        and response.get("status") == "ok"
        and response.get("request_id") == request_id
        and response.get("sequence") == sequence
        and isinstance(response.get("payload"), str)
    )


def send_tcp_request(
    payload,
    sequence=1,
    delay_ms=0,
    timeout=SOCKET_TIMEOUT,
    return_packet_sent=False,
):
    request_id = str(uuid.uuid4())
    request = {
        "request_id": request_id,
        "sequence": sequence,
        "payload": payload,
        "delay_ms": delay_ms,
    }
    started = time.perf_counter()
    packet_sent = False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect((HOST, TCP_PORT))
            client.sendall(_encode(request) + b"\n")
            packet_sent = True
            buffer = b""
            while b"\n" not in buffer:
                chunk = client.recv(4096)
                if not chunk:
                    raise ConnectionError("TCP server closed the connection")
                buffer += chunk
            response = _decode(buffer.split(b"\n", 1)[0])
    except TimeoutError as error:
        error.packet_sent = packet_sent
        raise
    except OSError as error:
        connection_error = ConnectionError(
            f"TCP connection failed: {error}"
        )
        connection_error.packet_sent = packet_sent
        raise connection_error from error
    except ValueError as error:
        error.packet_sent = packet_sent
        raise
    elapsed = time.perf_counter() - started
    if not _validate_response(response, request_id, sequence):
        error = ValueError("TCP server returned an invalid response")
        error.packet_sent = packet_sent
        raise error
    payload_bytes = len(response["payload"].encode("utf-8"))
    if return_packet_sent:
        return elapsed, payload_bytes, packet_sent
    return elapsed, payload_bytes


def send_udp_request(
    payload,
    sequence=1,
    delay_ms=0,
    drop_percent=0,
    drop_packet=None,
    timeout=SOCKET_TIMEOUT,
    return_packet_sent=False,
):
    request_id = str(uuid.uuid4())
    request = {
        "request_id": request_id,
        "sequence": sequence,
        "payload": payload,
        "delay_ms": delay_ms,
        "drop_percent": drop_percent,
        "drop_packet": drop_packet,
    }
    started = time.perf_counter()
    packet_sent = False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(timeout)
            client.sendto(_encode(request), (HOST, UDP_PORT))
            packet_sent = True
            data, _ = client.recvfrom(8192)
            response = _decode(data)
    except TimeoutError as error:
        error.packet_sent = packet_sent
        raise
    except OSError as error:
        connection_error = ConnectionError(
            f"UDP datagram send failed: {error}"
        )
        connection_error.packet_sent = packet_sent
        raise connection_error from error
    except ValueError as error:
        error.packet_sent = packet_sent
        raise
    elapsed = time.perf_counter() - started
    if not _validate_response(response, request_id, sequence):
        error = ValueError("UDP server returned an invalid response")
        error.packet_sent = packet_sent
        raise error
    payload_bytes = len(response["payload"].encode("utf-8"))
    if return_packet_sent:
        return elapsed, payload_bytes, packet_sent
    return elapsed, payload_bytes


def run_standalone():
    start_background_services()
    print(
        f"Sampark socket service listening on localhost "
        f"TCP {TCP_PORT} and UDP {UDP_PORT}"
    )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop_background_services()


if __name__ == "__main__":
    run_standalone()
