"""Bounded Prometheus metrics for the single-process ASGI application."""

from prometheus_client import (
    CollectorRegistry, Counter, GCCollector, Histogram, PlatformCollector, ProcessCollector,
    start_http_server,
)

_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
_BUCKETS = (0.005, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
_OPERATIONS = {
    "/api/preview": "import",
    "/api/confirm": "import",
    "/api/map/geo-import/preview": "import",
    "/api/map/geo-import/confirm": "import",
    "/api/office-energy/preview": "import",
    "/api/office-energy/confirm": "import",
    "/api/office-energy/ocr": "ocr",
    "/api/office-energy/receipt-ocr": "ocr",
    "/api/map/route": "routing",
    "/api/demo/navigation": "routing",
    "/api/demo/simulation": "simulation",
    "/api/demo/simulation/aging": "simulation",
    "/api/demo/simulation/closure": "simulation",
    "/api/demo/simulation/crisis": "simulation",
    "/api/demo/simulation/history/repeat": "simulation",
    "/api/demo/simulation/modernization": "simulation",
    "/api/demo/simulation/monte-carlo": "simulation",
    "/api/demo/simulation/office": "simulation",
    "/api/copilot/answer": "copilot",
    "/api/copilot/stream": "copilot",
}


class Metrics:
    def __init__(self):
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        GCCollector(registry=self.registry)
        self.requests = Counter("pei_http_requests_total", "HTTP requests by response status class.",
                                ("method", "route", "status_class"), registry=self.registry)
        self.request_duration = Histogram(
            "pei_http_request_duration_seconds", "Time to response headers in seconds.",
            ("method", "route"), buckets=_BUCKETS, registry=self.registry,
        )
        self.operations = Counter("pei_operations_total", "Requests to application operations by HTTP outcome.",
                                  ("operation", "outcome"), registry=self.registry)
        self.operation_duration = Histogram(
            "pei_operation_duration_seconds", "Time to response headers for application operations in seconds.",
            ("operation",), buckets=_BUCKETS, registry=self.registry,
        )

        self.copilot_duration = Histogram(
            "pei_copilot_answer_seconds", "Time to complete an answer.", buckets=_BUCKETS, registry=self.registry,
        )
        self.copilot_first_block = Histogram(
            "pei_copilot_first_block_seconds", "Time to first validated streaming block.",
            buckets=_BUCKETS, registry=self.registry,
        )
        self.copilot_tool = Histogram(
            "pei_copilot_tool_seconds", "Time spent in each scoped research tool.",
            ("topic",), buckets=_BUCKETS, registry=self.registry,
        )
        self.copilot_outcome = Counter(
            "pei_copilot_answers_total", "Research outcomes including fallback.",
            ("mode", "reason"), registry=self.registry,
        )

    def serve(self, address, port):
        server, _ = start_http_server(port, addr=address, registry=self.registry)
        return server

    def observe(self, request, status, duration):
        method = request.method if request.method in _METHODS else "OTHER"
        # Matched route templates have bounded cardinality. Unmatched URLs never become labels.
        route = getattr(request.scope.get("route"), "path", None)
        if not route:
            route = "static" if request.url.path.startswith("/frontend-assets/assets/") else "unmatched"
        self.requests.labels(method, route, f"{status // 100}xx").inc()
        self.request_duration.labels(method, route).observe(duration)
        operation = _OPERATIONS.get(route) if method == "POST" else None
        if operation:
            outcome = "error" if status >= 500 else "rejected" if status >= 400 else "success"
            self.operations.labels(operation, outcome).inc()
            self.operation_duration.labels(operation).observe(duration)
