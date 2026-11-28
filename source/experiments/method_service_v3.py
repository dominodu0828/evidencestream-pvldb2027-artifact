"""Shared V3 method service and direct/HTTP dispatch primitives.

This module does not start services on import. A caller must explicitly create a
service and bind it to loopback or a configured trusted interface.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class MethodService:
    """Serialize access and expose a common admit/batch/read API across methods."""

    def __init__(self, adapter, *, method_name: str):
        self.adapter = adapter
        self.method_name = method_name
        self.lock = threading.RLock()
        self.request_trace: list[dict[str, Any]] = []
        self.failed = False

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        if self.failed:
            raise RuntimeError("method service fail-closed")
        if not isinstance(request, dict):
            raise ValueError("request must be a JSON object")
        op = request.get("op")
        started = time.perf_counter_ns()
        try:
            with self.lock:
                if op == "batch_apply":
                    result = self.adapter.apply_batch(
                        request["events"], batch_id=request["batch_id"],
                        first_arrival_index=request["first_arrival_index"])
                elif op == "read":
                    result = {"output": self.adapter.read(), "visible_prefix_seq": self.adapter.log.count()}
                elif op == "recover_validate":
                    result = {"output": self.adapter.recover(), "visible_prefix_seq": self.adapter.log.count()}
                else:
                    raise ValueError(f"unsupported operation: {op!r}")
            return {"status":"ok", "method":self.method_name, "result":result}
        except BaseException as exc:
            if op in ("batch_apply", "recover_validate"):
                self.failed = True
            elif isinstance(exc, (RuntimeError, ConnectionError, TimeoutError)):
                self.failed = True
            raise
        finally:
            self.request_trace.append({"op":op,"started_monotonic_ns":started,
                                      "elapsed_ns":time.perf_counter_ns()-started})

    def close(self):
        self.adapter.close()


class _Handler(BaseHTTPRequestHandler):
    server_version = "EvidenceStreamMethodServiceV3/1"
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def do_POST(self):
        if self.path != "/v3/dispatch":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 64 * 1024 * 1024:
                self.send_error(413)
                return
            payload = self.rfile.read(size)
            request = json.loads(payload)
            result = self.server.service.dispatch(request)
            body = canonical(result)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Request-SHA256", sha256(payload))
            self.end_headers()
            self.wfile.write(body)
            self.server.http_trace.append({"request_bytes":len(payload),"response_bytes":len(body),
                                           "request_sha256":sha256(payload),
                                           "response_sha256":sha256(body)})
        except BaseException as exc:
            body = canonical({"status":"error","error":type(exc).__name__,"message":str(exc)})
            self.send_response(500)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.server.service.failed = True

    def log_message(self, fmt, *args):
        return


class MethodHTTPServer(ThreadingHTTPServer):
    daemon_threads = False
    allow_reuse_address = False

    def __init__(self, address, service: MethodService):
        super().__init__(address, _Handler)
        self.service = service
        self.http_trace: list[dict[str, Any]] = []


def direct_dispatch(service: MethodService, request: dict[str, Any]) -> tuple[dict[str, Any], dict[str, int]]:
    body = canonical(request)
    start = time.perf_counter_ns()
    result = service.dispatch(request)
    elapsed = time.perf_counter_ns() - start
    response = canonical(result)
    return result, {"elapsed_ns":elapsed,"request_bytes":len(body),"response_bytes":len(response),
                    "request_sha256":sha256(body),"response_sha256":sha256(response)}


class MethodClient:
    """Use the same serialized request contract for direct and HTTP dispatch."""

    def __init__(self, service, *, http, timeout=60):
        from http.client import HTTPConnection
        self.service = service
        self.trace = []
        self.server = self.thread = self.connection = None
        if http:
            self.server = MethodHTTPServer(("127.0.0.1", 0), service)
            self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
            self.thread.start()
            self.connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=timeout)

    def call(self, request):
        if self.connection is None:
            result, trace = direct_dispatch(self.service, request)
        else:
            started = time.perf_counter_ns()
            payload = canonical(request)
            self.connection.request("POST", "/v3/dispatch", body=payload,
                                    headers={"Content-Type": "application/json"})
            reply = self.connection.getresponse()
            body = reply.read()
            trace = {"elapsed_ns": time.perf_counter_ns() - started,
                     "request_bytes": len(payload), "response_bytes": len(body),
                     "request_sha256": sha256(payload), "response_sha256": sha256(body),
                     "http_status": reply.status}
            self.trace.append({"op": request["op"], **trace})
            if reply.status != 200 or reply.getheader("X-Request-SHA256") != trace["request_sha256"]:
                raise RuntimeError(f"method HTTP dispatch failed ({reply.status}): {body[:1024]!r}")
            result = json.loads(body)
            if canonical(result) != body:
                raise RuntimeError("method service returned noncanonical JSON")
            return result["result"]
        self.trace.append({"op": request["op"], **trace})
        return result["result"]

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
        self.service.close()
